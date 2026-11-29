# SPDX-License-Identifier: Apache-2.0
"""Free-threaded evaluation, without HTTP (PLAN P9.5): the web client's list and form reads
of the shop in 1 and in N threads of one process, each thread with its own transactions.

  uv run python tools/bench/bench_threads_orm.py [threads] [database URL]     # GIL build
  ~/.venvs/modora-3.14t/bin/python tools/bench/bench_threads_orm.py [threads] [URL]
"""

from __future__ import annotations

import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import flows

ROUNDS = 150


def work(registry, ids: list[int], rounds: int) -> None:  # type: ignore[no-untyped-def]
    for n in range(rounds):
        with registry.cursor() as cr:  # one transaction per "request", like the server
            env = flows.user_env(cr)
            orders = env["shop.order"]
            orders.search_read_spec(flows.LIST_SPEC, [], 0, 80)
            orders.browse(ids[n % len(ids)]).read_spec(flows.FORM_SPEC)


def main() -> int:
    threads = int(sys.argv[1]) if len(sys.argv) > 1 else 4
    url = sys.argv[2] if len(sys.argv) > 2 else "sqlite://"
    gil = getattr(sys, "_is_gil_enabled", lambda: True)()
    with (
        tempfile.TemporaryDirectory() as folder,
        flows.shop_database(url, Path(folder)) as registry,
    ):
        ids = flows.populate(registry, 2000)
        work(registry, ids, 10)  # warm up
        start = time.perf_counter()
        work(registry, ids, ROUNDS)
        single = time.perf_counter() - start
        workers = [
            threading.Thread(target=work, args=(registry, ids, ROUNDS)) for _ in range(threads)
        ]
        start = time.perf_counter()
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        many = time.perf_counter() - start
    print(f"{sys.version.split()[0]} GIL={gil}: 1 thread {ROUNDS / single:6.1f} requests/s, "
          f"{threads} threads {threads * ROUNDS / many:6.1f} requests/s "
          f"({threads * ROUNDS / many / (ROUNDS / single):.2f}x)")  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main())
