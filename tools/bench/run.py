# SPDX-License-Identifier: Apache-2.0
"""Benchmark runner: runs the suites, prints one table, optionally saves and compares results.

Run:
  uv run --group bench python tools/bench/run.py                       # all SQLite suites
  uv run --group bench python tools/bench/run.py --only db,json
  uv run --group bench python tools/bench/run.py --pg-url postgresql://u:p@localhost/db
  uv run --group bench python tools/bench/run.py --json results.json --compare baseline.json

``--pg-url`` (or ``MODORA_BENCH_PG_URL``) adds the PostgreSQL suites. ``--compare`` exits with
status 1 when a case is more than ``--max-regression`` (default 20%) slower than the baseline.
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

import bench_core
import bench_pg

Suite = Callable[[Path, str | None], None]

SUITES: dict[str, Suite] = {
    "db": lambda tmp, pg: bench_core.bench_db(tmp),
    "field": lambda tmp, pg: bench_core.bench_field(),
    "json": lambda tmp, pg: bench_core.bench_json(),
    "listjson": lambda tmp, pg: bench_core.bench_listjson(tmp),
    "view": lambda tmp, pg: bench_core.bench_view(),
    "pdf": lambda tmp, pg: bench_core.bench_pdf(tmp),
    "pgdb": lambda tmp, pg: bench_pg.bench_pg(pg) if pg else None,
}
PG_SUITES = {"pgdb"}


def print_table(rows: list[dict]) -> None:
    print()
    header = f"{'suite':<9} {'case':<58} {'ms':>10} {'ns/item':>9}"
    print(header)
    print("-" * len(header))
    for row in rows:
        per = f"{row['ns_per_item']:9.0f}" if row["ns_per_item"] is not None else " " * 9
        print(f"{row['suite']:<9} {row['case']:<58} {row['ms']:10.2f} {per}")


def compare(rows: list[dict], baseline_path: Path, max_regression: float) -> int:
    baseline = {
        (r["suite"], r["case"]): r["ms"]
        for r in orjson.loads(baseline_path.read_bytes())["results"]
    }
    failures = 0
    print(f"\ncompared with {baseline_path} (max regression {max_regression:.0%}):")
    for row in rows:
        before = baseline.get((row["suite"], row["case"]))
        if not before:
            continue
        ratio = row["ms"] / before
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
            SUITES[name](Path(d), args.pg_url)

    rows = [
        {
            "suite": suite,
            "case": label,
            "ms": seconds * 1000,
            "ns_per_item": seconds / per * 1e9 if per else None,
        }
        for suite, label, seconds, per in bench_core.RESULTS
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
        return compare(rows, args.compare, args.max_regression)
    return 0


if __name__ == "__main__":
    sys.exit(main())
