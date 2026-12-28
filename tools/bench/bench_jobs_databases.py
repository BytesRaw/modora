# SPDX-License-Identifier: Apache-2.0
"""One process of job workers for many databases (PLAN P25.3): whether each runs its jobs, how
long a job waits while another database has a full queue, and what databases without work cost.

  uv run python tools/bench/bench_jobs_databases.py [databases] [server URL]

The databases are made next to the one of the URL and dropped at the end. Ten take a minute, fifty
about three (stop it with Ctrl+C: it drops them then too).
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.engine import make_url

from modora.db import Database
from modora.db.manage import copy_database, create_database, drop_database
from modora.jobs import JobRunner
from modora.modules import Loader, Registries

ADDONS = ["contact", "mail", "agenda", "crm", "discuss", "ai", "attribution"]
THREADS = 4
QUEUE = 300

INSERT = sa.text(
    "INSERT INTO sys_job (name, uuid, state, queue, priority, eta, model, method, record_ids, "
    "args, kwargs, context, user_id, retry, max_retries) VALUES ('bench', :uuid, 'pending', "
    "'default', 10, :now, 'sys.config', 'get_param', '[]', '[\"nothing\"]', '{}', '{}', 1, 0, 5)"
)
LEFT = sa.text("SELECT count(*) FROM sys_job WHERE state IN ('pending', 'started')")
FAILED = sa.text("SELECT count(*) FROM sys_job WHERE state = 'failed'")


def queue(url: str, count: int = 1) -> None:
    from modora.db.listen import notify
    from modora.orm.fields import Datetime

    database = Database(url, pool_size=1)
    with database.cursor() as cr:
        for _ in range(count):
            cr.execute(INSERT, {"uuid": str(uuid.uuid4()), "now": Datetime.now()})
        notify(cr, "sys_job")
    database.dispose()


def ask(url: str, question: sa.TextClause) -> int:
    database = Database(url, pool_size=1)
    try:
        with database.cursor() as cr:
            return int(cr.execute(question).scalar() or 0)
    finally:
        database.dispose()


def until_done(urls: list[str], seconds: float = 300.0, every: float = 0.02) -> float:
    started = time.monotonic()
    left = list(urls)
    while left:
        while left and not ask(left[0], LEFT):  # one at a time: asking costs time as well
            left.pop(0)
        if time.monotonic() - started > seconds:
            raise SystemExit(f"{len(left)} databases have jobs left after {seconds:.0f} s")
        time.sleep(every)
    return time.monotonic() - started


def memory() -> float:
    """MB this process has in memory (Linux)."""
    status = Path("/proc/self/status")
    if not status.exists():
        return 0.0
    line = next(x for x in status.read_text().splitlines() if x.startswith("VmRSS"))
    return int(line.split()[1]) / 1024


class Peak(threading.Thread):
    """The most memory and connections seen while it runs."""

    def __init__(self, url: str, prefix: str) -> None:
        super().__init__(daemon=True)
        self.url, self.prefix = url, prefix
        self.memory = 0.0
        self.connections = 0
        self.done = threading.Event()

    def count(self) -> int:
        if not self.url.startswith("postgresql"):
            return 0
        return ask(self.url, sa.text(
            "SELECT count(*) FROM pg_stat_activity "
            "WHERE datname LIKE :like").bindparams(like=f"{self.prefix}%"))  # fmt: skip

    def run(self) -> None:
        while not self.done.wait(0.5):
            self.memory = max(self.memory, memory())
            self.connections = max(self.connections, self.count())


def room(server: str, count: int) -> None:
    """Leave the others on the server their connections."""
    if server.startswith("sqlite"):
        return
    free = ask(server, sa.text(
        "SELECT current_setting('max_connections')::int - (SELECT count(*) FROM pg_stat_activity)"
    ))  # fmt: skip
    if free < count + 4 * THREADS + 15:
        raise SystemExit(f"{free} free connections are too few for {count} databases")


def main() -> int:
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    server = sys.argv[2] if len(sys.argv) > 2 else "sqlite://"
    prefix = f"modora_test_{uuid.uuid4().hex[:8]}"
    made: list[str] = []
    with tempfile.TemporaryDirectory() as folder:

        def url(n: int) -> str:
            if server.startswith("sqlite"):
                return f"sqlite:///{(Path(folder) / f'{prefix}_{n}.db').as_posix()}"
            found = make_url(server).set(database=f"{prefix}_{n}")
            return found.render_as_string(hide_password=False)

        urls = [url(n) for n in range(count)]
        room(server, count)
        try:
            create_database(urls[0])
            made.append(urls[0])
            loader = Loader(urls[0])
            with loader.init(ADDONS).environment() as env:  # what wakes a database all day
                env["sys.cron"].search([("interval_type", "=", "days")]).write({"active": False})
            loader.database.dispose()
            made += urls[1:]
            with ThreadPoolExecutor(4) as pool:
                list(pool.map(lambda other: copy_database(urls[0], other), urls[1:]))
            measure(urls, server, prefix)
        finally:
            with ThreadPoolExecutor(4) as pool:
                list(pool.map(drop_database, made))
    return 0


def measure(urls: list[str], server: str, prefix: str) -> None:
    registries = Registries()
    loads: list[str] = []
    registries.on_open = lambda database: loads.append(database.name)
    runner = JobRunner(registries, urls, concurrency=THREADS, idle=2.0)
    print(f"{len(urls)} databases, {THREADS} threads, {memory():.0f} MB before")
    for url in urls:
        queue(url)
    peak = Peak(server, prefix)
    peak.start()
    thread = threading.Thread(target=runner.serve)
    cpu = time.process_time()
    thread.start()
    try:
        seconds = until_done(urls, every=0.5)
        print(f"a job and the hourly actions of every database: {seconds:.1f} s, "
              f"{time.process_time() - cpu:.1f} s CPU")  # fmt: skip
        until = time.monotonic() + 30
        while any(registries.peek(url) for url in urls) and time.monotonic() < until:
            time.sleep(0.2)
        time.sleep(7)  # the last connections close, and freed memory goes back to the system
        loaded = sum(registries.peek(url) is not None for url in urls)
        print(f"loaded {len(loads)} times")
        print(f"most at once: {peak.memory:.0f} MB, {peak.connections} connections")
        print(f"idle: {memory():.0f} MB, {peak.count()} connections, {loaded} loaded")
        cpu = time.process_time()
        peak.done.set()
        time.sleep(5)
        print(f"idle: {(time.process_time() - cpu) * 200:.1f} ms CPU a second")
        queue(urls[0], QUEUE)
        waits = []
        for url in urls[1:6]:
            queue(url)
            waits.append(until_done([url]))
        print(f"behind a queue of {QUEUE} in another database (each loaded anew): "
              f"{min(waits):.2f} to {max(waits):.2f} s; {ask(urls[0], LEFT)} of it left")  # fmt: skip
        until_done(urls)
        print(f"failed jobs: {sum(ask(url, FAILED) for url in urls)}")
    finally:
        peak.done.set()
        runner.stop()
        thread.join(timeout=60)
        registries.close()


if __name__ == "__main__":
    os.environ.setdefault("MODORA_DATA_DIR", tempfile.gettempdir())
    raise SystemExit(main())
