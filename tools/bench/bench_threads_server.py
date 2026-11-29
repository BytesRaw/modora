# SPDX-License-Identifier: Apache-2.0
"""Free-threaded evaluation (PLAN P9.5): the same requests against ``modora run`` served by
threads in one process, on the GIL build and on the free-threaded build, and by processes.

Run (each server interpreter needs Modora and the shop installed):
  uv run python tools/bench/bench_threads_server.py \\
      --server "gil threads=.venv/bin/python:1" \\
      --server "gil 4 processes=.venv/bin/python:4" \\
      --server "free-threaded threads=$HOME/.venvs/modora-3.14t/bin/python:1"

Each server serves a SQLite database with the shop app and 2,000 orders; ``--clients``
client threads (in separate processes, so the load generator is not limited by one GIL) send,
for ``--seconds``, a mix of the web client's calls: a list of 80 orders (``search_read_spec``)
and an order form (``read_spec`` with lines), authenticated with an API key.
"""

from __future__ import annotations

import argparse
import http.client
import json
import multiprocessing
import os
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

LIST = {"kwargs": {"spec": {"name": {}, "date": {}, "customer_id": {"fields": {"display_name": {}}},
                            "amount_total": {}, "state": {}}, "limit": 80}}  # fmt: skip
FORM_SPEC = {"name": {}, "state": {}, "amount_total": {}, "customer_id": {"fields": {"display_name": {}}},
             "line_ids": {"fields": {"product": {}, "quantity": {}, "price": {}, "subtotal": {}}}}  # fmt: skip


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def prepare(folder: Path) -> tuple[str, str, list[int]]:
    """A SQLite database with the shop and 2,000 orders; returns (url, api key, order ids)."""
    import flows

    from modora.db import Database
    from modora.modules import Loader

    url = f"sqlite:///{(folder / 'server.db').as_posix()}"
    registry = Loader(Database(url), data_dir=folder / "data").init(["shop"])
    ids = flows.populate(registry, 2000)
    with registry.environment() as env:
        key = env["sys.api_key"]._generate(env.ref("base.user_admin").id, "bench")
    registry.database.dispose()
    return url, key, ids


def _client(args: tuple[int, str, list[int], float, int]) -> list[float]:
    port, key, ids, seconds, seed = args
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    latencies: list[float] = []
    deadline = time.perf_counter() + seconds
    n = seed
    while time.perf_counter() < deadline:
        n += 1
        if n % 2:
            path, body = "/rpc/shop.order/search_read_spec", LIST
        else:
            path = "/rpc/shop.order/read_spec"
            body = {"ids": [ids[n % len(ids)]], "args": [FORM_SPEC]}
        start = time.perf_counter()
        connection.request("POST", path, json.dumps(body), headers)
        response = connection.getresponse()
        response.read()
        if response.status != 200:
            raise RuntimeError(f"{path}: {response.status}")
        latencies.append(time.perf_counter() - start)
    connection.close()
    return latencies


def run_server(
    python: str, workers: int, url: str, folder: Path
) -> tuple[subprocess.Popen[bytes], int]:
    port = _free_port()
    env = {**os.environ, "MODORA_LOG_LEVEL": "warning", "MODORA_DATA_DIR": str(folder / "data")}
    command = [python, "-c", "from modora.cli import main; main()", "run", "-d", url,
               "--port", str(port), "--workers", str(workers), "--no-build"]  # fmt: skip
    process = subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return process, port
        except OSError:
            if process.poll() is not None:
                output = process.stderr.read().decode() if process.stderr else ""
                raise RuntimeError(f"the server stopped: {output}") from None
            time.sleep(0.2)
    raise RuntimeError("the server did not start")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--server", action="append", required=True,
                        help='"label=python:workers" (repeatable)')  # fmt: skip
    parser.add_argument("--clients", type=int, default=8)
    parser.add_argument("--seconds", type=float, default=15)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="modora-threads-") as name:
        folder = Path(name)
        url, key, ids = prepare(folder)
        print(f"{args.clients} clients, {args.seconds:.0f} s each, list of 80 + form, SQLite\n")
        print(f"{'server':<34} {'req/s':>8} {'p50 ms':>8} {'p95 ms':>8} {'GIL':>5}")
        for spec in args.server:
            label, _, target = spec.partition("=")
            python, _, workers = target.rpartition(":")
            process, port = run_server(python, int(workers or 1), url, folder)
            try:
                _client((port, key, ids, 1.0, 0))  # warm up registries, views, caches
                with multiprocessing.Pool(args.clients) as pool:
                    results = pool.map(
                        _client, [(port, key, ids, args.seconds, i) for i in range(args.clients)]
                    )
                latencies = sorted(x for batch in results for x in batch)
                rate = len(latencies) / args.seconds
                p50 = statistics.median(latencies) * 1000
                p95 = latencies[int(len(latencies) * 0.95)] * 1000
                gil = subprocess.run(
                    [python, "-c", "import sys; print(getattr(sys, '_is_gil_enabled', lambda: True)())"],
                    capture_output=True, text=True, check=True,
                ).stdout.strip()  # fmt: skip
                print(f"{label:<34} {rate:8.0f} {p50:8.1f} {p95:8.1f} {gil:>5}")
            finally:
                process.terminate()
                process.wait(timeout=30)
    return 0


if __name__ == "__main__":
    sys.exit(main())
