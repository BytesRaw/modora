# SPDX-License-Identifier: Apache-2.0
"""Profile the shop's reference flows (PLAN P9.1): time, SQL and Python hot spots.

Run:
  uv run --group bench python tools/bench/profile_flows.py --pg-url postgresql://…/modora_bench
  uv run --group bench python tools/bench/profile_flows.py --only "list load" --top 15

For each flow it prints the wall time, the number of SQL statements and the time spent in
them (by kind), then, with pyinstrument sampling, the functions with the most self time
(time spent in their own code, not in what they call), grouped by function, across flows.
SQLite is used without ``--pg-url``.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

os.environ.setdefault("PYINSTRUMENT_IGNORE_OVERHEAD_WARNING", "1")
sys.path.insert(0, str(Path(__file__).parent))

import flows as reference

from modora.orm import Environment


def _self_times(frame, totals: dict[str, float]) -> None:  # type: ignore[no-untyped-def]
    # pyinstrument records a frame's own time in synthetic "[self]" children
    real = [child for child in frame.children if not child.is_synthetic]
    own = frame.time - sum(child.time for child in real)
    if own > 0 and not frame.is_synthetic:
        path = frame.file_path_short or "?"
        totals[f"{frame.function} ({path}:{frame.line_no})"] += own
    for child in real:
        _self_times(child, totals)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pg-url", default=os.environ.get("MODORA_BENCH_PG_URL"))
    parser.add_argument("--only", help="run the flows whose name contains this text")
    parser.add_argument("--top", type=int, default=10, help="hot spots to list")
    parser.add_argument("--no-profile", action="store_true", help="time and SQL only")
    args = parser.parse_args()

    from pyinstrument import Profiler

    url = args.pg_url or ""
    hot: dict[str, float] = defaultdict(float)
    with tempfile.TemporaryDirectory(prefix="modora-profile-") as folder:
        target = url or "sqlite"
        with reference.shop_database(url or "sqlite://", Path(folder)) as registry:
            started = time.perf_counter()
            ids = reference.populate(registry)
            print(f"database: {target.split('@')[-1]}; {len(ids):,} orders created in "
                  f"{time.perf_counter() - started:.1f} s\n")  # fmt: skip
            header = f"{'flow':<46} {'ms':>9} {'queries':>8} {'SQL ms':>8} {'Python ms':>10}"
            print(header)
            print("-" * len(header))
            for name, flow in reference.flows(ids).items():
                if args.only and args.only not in name:
                    continue
                cr = registry.cursor(immediate=True)
                try:
                    env: Environment = reference.user_env(cr)
                    env.invalidate_all()
                    profiler = None if args.no_profile else Profiler(interval=0.001)
                    with reference.capture_sql(registry.database) as log:
                        if profiler:
                            profiler.start()
                        start = time.perf_counter()
                        flow(env)
                        env.flush_all()
                        elapsed = time.perf_counter() - start
                        if profiler:
                            profiler.stop()
                    cr.rollback()
                finally:
                    cr.close()
                print(f"{name:<46} {elapsed * 1000:9.0f} {log.count:8d} "
                      f"{log.seconds * 1000:8.0f} {(elapsed - log.seconds) * 1000:10.0f}")  # fmt: skip
                kinds = ", ".join(f"{k} {n}x {s * 1000:.0f} ms"
                                  for k, (n, s) in sorted(log.by_kind.items()))  # fmt: skip
                print(f"{'':<4}{kinds}")
                if profiler and profiler.last_session:
                    root = profiler.last_session.root_frame()
                    if root is not None:
                        _self_times(root, hot)
    if hot:
        total = sum(hot.values())
        print(f"\ntop {args.top} functions by self time (all flows, {total:.1f} s sampled):")
        for name, seconds in sorted(hot.items(), key=lambda item: -item[1])[: args.top]:
            print(f"  {seconds:7.2f} s  {seconds / total:5.1%}  {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
