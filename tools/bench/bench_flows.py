# SPDX-License-Identifier: Apache-2.0
"""The shop's reference flows as benchmark cases (PLAN P9.2): list load 80/1k/10k rows, form
load, confirm 1,000 orders, ``read_group`` dashboards, import 50k rows, plus the creation of the 10,000
orders they run on. Each flow runs in its own transaction, rolled back afterwards, as the
admin user with a cold cache; ``MODORA_BENCH_FLOW_REPEAT`` (default 3) keeps the fastest of
that many runs of the read-only flows."""

from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

import flows as reference
from bench_core import report, suite

READ_ONLY = ("list load", "form load", "dashboards")
REPEAT = int(os.environ.get("MODORA_BENCH_FLOW_REPEAT", "3"))


def bench_flows(url: str, suite_name: str) -> None:
    suite(suite_name)
    kind = "PostgreSQL" if url.startswith("postgresql") else "SQLite"
    print(f"{suite_name}: shop reference flows on {kind}, {reference.ORDERS:,} orders")
    with (
        tempfile.TemporaryDirectory(prefix="modora-flows-") as folder,
        reference.shop_database(url, Path(folder)) as registry,
    ):
        start = time.perf_counter()
        ids = reference.populate(registry)
        report(f"create {len(ids):,} orders with 1-5 lines", time.perf_counter() - start, len(ids))
        for name, flow in reference.flows(ids).items():
            runs = REPEAT if name.startswith(READ_ONLY) else 1
            best = None
            for _ in range(runs):
                cr = registry.cursor(immediate=True)
                try:
                    env = reference.user_env(cr)
                    env.invalidate_all()
                    began = time.perf_counter()
                    flow(env)
                    env.flush_all()
                    elapsed = time.perf_counter() - began
                    cr.rollback()
                finally:
                    cr.close()
                best = elapsed if best is None else min(best, elapsed)
            assert best is not None
            report(name, best)
