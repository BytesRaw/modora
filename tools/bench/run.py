# SPDX-License-Identifier: Apache-2.0
"""Benchmark runner: runs the suites, prints one table, optionally saves and compares results.

Run:
  uv run --group bench python tools/bench/run.py                       # all SQLite suites
  uv run --group bench python tools/bench/run.py --only db,json
  uv run --group bench python tools/bench/run.py --pg-url postgresql://u:p@localhost/db
  uv run --group bench python tools/bench/run.py --json results.json --compare baseline.json

``--pg-url`` (or ``MODORA_BENCH_PG_URL``) adds the PostgreSQL suites. ``--compare`` exits with
status 1 when a case is more than ``--max-regression`` (default 20%) slower than the baseline.
Recorded numbers do not carry over between machines, so CI gates with ``ab.py`` instead.
The compared suites (``orm``, ``pgorm``) time most cases once per run, so they run ``--repeat``
times (default 3, each on fresh tables) and keep each case's fastest time: one slow run on a
shared CI machine is noise, not a regression.
"""

from __future__ import annotations

import argparse
import os
import platform
import sqlite3
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

import orjson

sys.path.insert(0, str(Path(__file__).parent))

import bench_api
import bench_catalog
import bench_core
import bench_crm
import bench_discuss
import bench_flows
import bench_orm
import bench_pg
import bench_purchasing
import bench_sales

Suite = Callable[[Path, str | None], None]

SUITES: dict[str, Suite] = {
    "db": lambda tmp, pg: bench_core.bench_db(tmp),
    "field": lambda tmp, pg: bench_core.bench_field(),
    "json": lambda tmp, pg: bench_core.bench_json(),
    "listjson": lambda tmp, pg: bench_core.bench_listjson(tmp),
    "view": lambda tmp, pg: bench_core.bench_view(),
    "pdf": lambda tmp, pg: bench_core.bench_pdf(tmp),
    "orm": lambda tmp, pg: bench_orm.bench_orm(f"sqlite:///{(tmp / 'orm.db').as_posix()}", "orm"),
    "api": lambda tmp, pg: bench_api.bench_api(f"sqlite:///{(tmp / 'api.db').as_posix()}", "api"),
    "pgdb": lambda tmp, pg: bench_pg.bench_pg(pg) if pg else None,
    "pgorm": lambda tmp, pg: bench_orm.bench_orm(pg, "pgorm") if pg else None,
    "pgapi": lambda tmp, pg: bench_api.bench_api(pg, "pgapi") if pg else None,
    "flows": lambda tmp, pg: bench_flows.bench_flows("sqlite://", "flows"),
    "pgflows": lambda tmp, pg: bench_flows.bench_flows(pg, "pgflows") if pg else None,
    "pgdiscuss": lambda tmp, pg: bench_discuss.bench_discuss(pg, "pgdiscuss") if pg else None,
    "pgcrm": lambda tmp, pg: bench_crm.bench_crm(pg, "pgcrm") if pg else None,
    "pgcatalog": lambda tmp, pg: bench_catalog.bench_catalog(pg, "pgcatalog") if pg else None,
    "pgpurchasing": lambda tmp, pg: (
        bench_purchasing.bench_purchasing(pg, "pgpurchasing") if pg else None
    ),
    "pgsales": lambda tmp, pg: bench_sales.bench_sales(pg, "pgsales") if pg else None,
}
PG_SUITES = {"pgdb", "pgorm", "pgapi", "pgflows", "pgdiscuss", "pgcrm", "pgcatalog",
             "pgpurchasing", "pgsales"}  # fmt: skip
# Suites compared as ratios to their reference case, so a baseline travels between machines.
NORMALIZED = {"orm": bench_orm.REFERENCE, "pgorm": bench_orm.REFERENCE}


def print_table(rows: list[dict]) -> None:
    print()
    header = f"{'suite':<9} {'case':<58} {'ms':>10} {'ns/item':>9}"
    print(header)
    print("-" * len(header))
    for row in rows:
        per = f"{row['ns_per_item']:9.0f}" if row["ns_per_item"] is not None else " " * 9
        print(f"{row['suite']:<9} {row['case']:<58} {row['ms']:10.2f} {per}")


def _normalized(rows: list[dict]) -> dict[tuple[str, str], float]:
    """ms per case; for NORMALIZED suites, divided by the suite's reference case."""
    refs = {r["suite"]: r["ms"] for r in rows if NORMALIZED.get(r["suite"]) == r["case"]}
    result = {}
    for r in rows:
        ref = refs.get(r["suite"]) if r["suite"] in NORMALIZED else 1.0
        if ref:
            result[(r["suite"], r["case"])] = r["ms"] / ref
    return result


def compare(rows: list[dict], baseline_path: Path, max_regression: float, min_ms: float) -> int:
    baseline_rows = orjson.loads(baseline_path.read_bytes())["results"]
    baseline = _normalized(baseline_rows)
    too_short = {(r["suite"], r["case"]) for r in baseline_rows if r["ms"] < min_ms}
    current = _normalized(rows)
    failures = 0
    print(f"\ncompared with {baseline_path} (max regression {max_regression:.0%}):")
    for row in rows:
        key = (row["suite"], row["case"])
        before = baseline.get(key)
        if not before or key not in current or NORMALIZED.get(row["suite"]) == row["case"]:
            continue
        if key in too_short:  # too short to time reliably
            print(f"  {row['suite']:<9} {row['case']:<58} (skipped, < {min_ms:g} ms)")
            continue
        ratio = current[key] / before
        flag = "REGRESSION" if ratio > 1 + max_regression else ""
        failures += bool(flag)
        print(f"  {row['suite']:<9} {row['case']:<58} x{ratio:5.2f} {flag}")
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--only", help="comma-separated suites: " + ",".join(SUITES))
    parser.add_argument("--pg-url", default=os.environ.get("MODORA_BENCH_PG_URL"))
    parser.add_argument("--json", type=Path, help="write results to this file")
    parser.add_argument("--compare", type=Path, help="baseline JSON to compare with")
    parser.add_argument("--max-regression", type=float, default=0.20)
    parser.add_argument(
        "--repeat", type=int, default=3, help="runs of the compared suites (fastest counts)"
    )
    parser.add_argument(
        "--min-ms", type=float, default=20.0, help="ignore shorter cases in --compare"
    )
    args = parser.parse_args()

    selected = args.only.split(",") if args.only else list(SUITES)
    unknown = sorted(set(selected) - set(SUITES))
    if unknown:
        parser.error(f"unknown suite(s): {unknown}")
    if not args.pg_url:
        selected = [name for name in selected if name not in PG_SUITES]

    print(
        f"python {sys.version.split()[0]} on {platform.system()}, sqlite {sqlite3.sqlite_version}"
    )
    started = time.time()
    with tempfile.TemporaryDirectory(prefix="modora-bench-", ignore_cleanup_errors=True) as d:
        for name in selected:
            for run in range(max(1, args.repeat) if name in NORMALIZED else 1):
                folder = Path(d) / f"{name}-{run}"  # fresh SQLite files per run
                folder.mkdir()
                SUITES[name](folder, args.pg_url)

    fastest: dict[tuple[str, str], tuple[float, int | None]] = {}
    for suite, label, seconds, per in bench_core.RESULTS:
        key = (suite, label)
        if key not in fastest or seconds < fastest[key][0]:
            fastest[key] = (seconds, per)
    rows = [
        {
            "suite": suite,
            "case": label,
            "ms": seconds * 1000,
            "ns_per_item": seconds / per * 1e9 if per else None,
        }
        for (suite, label), (seconds, per) in fastest.items()
    ]
    print_table(rows)
    if args.json:
        meta = {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "sqlite": sqlite3.sqlite_version,
            "started": started,
            "postgresql": bool(args.pg_url),
        }
        args.json.write_bytes(
            orjson.dumps({"meta": meta, "results": rows}, option=orjson.OPT_INDENT_2)
        )
        print(f"\nresults written to {args.json}")
    if args.compare:
        return compare(rows, args.compare, args.max_regression, args.min_ms)
    return 0


if __name__ == "__main__":
    sys.exit(main())
