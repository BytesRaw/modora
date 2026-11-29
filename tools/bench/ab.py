# SPDX-License-Identifier: Apache-2.0
"""A/B benchmark gate: this checkout against a reference commit, on the same machine.

Timings recorded on one CI runner do not carry over to the next one: runners differ in CPU,
disk and PostgreSQL container, and the cases do not scale alike (one runner made the pgorm
Core reference 2.4x faster but `unlink` only 1.1x faster), so even ratios to a reference case
fail without a regression. This script therefore runs the compared suites of both checkouts in
turn, in the same job, ``--rounds`` times (interleaved, so a machine that slows down mid-job
slows both sides), keeps each side's fastest time per case and fails when a case is more than
``--max-regression`` slower than in the reference. The reference commit is ``meta.reference``
in ``tools/bench/baseline.json``; move it forward when a change is meant to alter the numbers.

Run:
  git worktree add ../modora-reference "$(jq -r .meta.reference tools/bench/baseline.json)"
  uv run --group bench python tools/bench/ab.py --reference ../modora-reference \\
      --pg-url postgresql://u:p@localhost/db --json ab-results.json

Each side runs ``uv run --frozen --group bench python tools/bench/run.py`` in its own checkout,
so it measures its own code and dependencies.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[2]


def _run(checkout: Path, suites: str, pg_url: str | None, out: Path) -> list[dict]:
    """One run of ``suites`` in ``checkout``; its result rows."""
    command = ["uv", "run", "--frozen", "--group", "bench", "python", "tools/bench/run.py"]
    command += ["--only", suites, "--json", str(out)]
    if pg_url:
        command += ["--pg-url", pg_url]
    if "--repeat" in (checkout / "tools" / "bench" / "run.py").read_text(encoding="utf-8"):
        command += ["--repeat", "1"]  # the rounds below repeat
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}  # each its own .venv
    subprocess.run(command, cwd=checkout, env=env, check=True, stdout=subprocess.DEVNULL)
    return json.loads(out.read_text(encoding="utf-8"))["results"]


def _commit(checkout: Path) -> str:
    """The commit a checkout is at (its path when it is not a git checkout)."""
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=checkout, capture_output=True, text=True, check=False
    )
    return result.stdout.strip() if result.returncode == 0 else str(checkout)


def _fastest(into: dict[tuple[str, str], float], rows: list[dict]) -> None:
    for row in rows:
        key = (row["suite"], row["case"])
        into[key] = min(row["ms"], into.get(key, row["ms"]))


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--reference", type=Path, required=True, help="reference checkout")
    parser.add_argument("--pg-url", default=os.environ.get("MODORA_BENCH_PG_URL"))
    parser.add_argument("--suites", help="default: orm, and pgorm with --pg-url")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--max-regression", type=float, default=0.20)
    parser.add_argument("--min-ms", type=float, default=20.0, help="ignore shorter cases")
    parser.add_argument("--json", type=Path, help="write the comparison to this file")
    args = parser.parse_args()
    suites = args.suites or ("orm,pgorm" if args.pg_url else "orm")
    reference = args.reference.resolve()

    sides: dict[str, dict[tuple[str, str], float]] = {"reference": {}, "head": {}}
    order: list[tuple[str, str]] = []
    with tempfile.TemporaryDirectory(prefix="modora-ab-") as tmp:
        for round_ in range(1, max(1, args.rounds) + 1):
            for side, checkout in (("reference", reference), ("head", HERE)):
                print(f"round {round_}/{args.rounds}: {side} ({checkout})", flush=True)
                rows = _run(checkout, suites, args.pg_url, Path(tmp) / f"{side}-{round_}.json")
                _fastest(sides[side], rows)
                order += [k for k in ((r["suite"], r["case"]) for r in rows) if k not in order]

    print(f"\nfastest of {args.rounds} rounds (max regression {args.max_regression:.0%}):")
    print(f"{'suite':<9} {'case':<58} {'reference':>10} {'head':>10} {'ratio':>6}")
    results, failures = [], 0
    for key in order:
        before, after = sides["reference"].get(key), sides["head"].get(key)
        if before is None or after is None:
            continue  # a case only one side has
        ratio = after / before if before else None
        flag = ""
        if key[1].startswith("Core reference"):
            flag = "(SQLAlchemy Core, not gated)"
        elif before < args.min_ms:
            flag = f"(skipped, < {args.min_ms:g} ms)"
        elif ratio is not None and ratio > 1 + args.max_regression:
            flag = "REGRESSION"
            failures += 1
        shown = f"x{ratio:5.2f}" if ratio is not None else ""
        print(f"{key[0]:<9} {key[1]:<58} {before:10.2f} {after:10.2f} {shown:>6} {flag}")
        results.append(
            {"suite": key[0], "case": key[1], "reference_ms": before, "ms": after, "ratio": ratio}
        )
    if args.json:
        meta = {
            "reference": _commit(reference),
            "head": _commit(HERE),
            "rounds": args.rounds,
            "suites": suites,
        }
        args.json.write_text(json.dumps({"meta": meta, "results": results}, indent=2) + "\n")
        print(f"\ncomparison written to {args.json}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
