# SPDX-License-Identifier: Apache-2.0
"""Thread scaling of a CPU-bound, dict-heavy workload: GIL vs free-threaded build.

Run:  uv run --no-project python tools/bench/bench_threads.py
      uv run --no-project --python 3.14t python tools/bench/bench_threads.py
"""

from __future__ import annotations

import sys
import threading
import time


def work() -> None:
    d = {i: float(i) for i in range(200_000)}
    s = 0.0
    for i in range(200_000):
        s += d[i] * 1.1


def run(n: int) -> float:
    threads = [threading.Thread(target=work) for _ in range(n)]
    start = time.perf_counter()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return time.perf_counter() - start


def main() -> None:
    run(1)
    run(8)  # warm-up
    one = min(run(1) for _ in range(3))
    eight = min(run(8) for _ in range(3))
    gil = getattr(sys, "_is_gil_enabled", lambda: True)()
    print(
        f"python {sys.version.split()[0]} GIL={'on' if gil else 'off'}: "
        f"1 thread {one * 1000:.0f} ms, 8 threads {eight * 1000:.0f} ms -> speedup x{8 * one / eight:.1f}"
    )


if __name__ == "__main__":
    main()
