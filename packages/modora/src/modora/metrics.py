# SPDX-License-Identifier: Apache-2.0
"""The numbers behind ``/web/metrics``, added up over the worker processes (PLAN P20.2).

Each process of ``modora run`` writes its own numbers into a file mapped into memory, in a folder
they share (``MODORA_METRICS_DIR``, made by :mod:`modora.http.serve` and removed with the server);
whichever process answers a scrape reads all of them. What a process counted stays counted when
it is replaced; what it had open does not. Without a folder (tests, embedding) a process knows
only its own numbers.

A file holds entries of a key (the name and labels, as text) and one or more doubles: a value,
or the buckets, sum and count of a histogram. Entries are only added, and a number is written in
place, so a reader needs no lock.

The labels name routes, statuses, queues and processes, never a record, a user or a database.
"""

from __future__ import annotations

import logging
import mmap
import os
import struct
import threading
import uuid
from bisect import bisect_left
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

import sqlalchemy as sa
from sqlalchemy import event

from modora import __version__
from modora.db import Database
from modora.orm.fields import Datetime

__all__ = ["BUCKETS", "Metrics", "count_jobs", "render"]

_logger = logging.getLogger(__name__)

SIZE = 1 << 20
"""Bytes of a process's file; only the pages written take memory."""
BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)
"""Upper bounds of the request time histogram, in seconds."""
_HEAD = struct.Struct("<HH")  # length of the key, count of the numbers; 0: no entry yet
_SEP = "\x1f"

#: name → (type, help)
DESCRIBED: dict[str, tuple[str, str]] = {
    "modora_info": ("gauge", "The version of the server."),
    "modora_http_requests_total": ("counter", "Requests answered."),
    "modora_http_request_seconds": (
        "histogram",
        "Time from reading a request to its answer, waiting for a thread included.",
    ),
    "modora_http_queries_total": ("counter", "Database queries of requests."),
    "modora_db_connections": ("gauge", "Database connections in use."),
    "modora_db_connections_limit": ("gauge", "Database connections the pools may open."),
    "modora_db_connection_waits_total": (
        "counter",
        "Times all connections of a pool were in use when one was needed.",
    ),
    "modora_db_connection_wait_seconds_total": ("counter", "Time spent waiting for them."),
    "modora_db_connection_refused_total": ("counter", "Times none became free in time."),
    "modora_live_connections": ("gauge", "Open live connections (/websocket)."),
    "modora_jobs": ("gauge", "Jobs waiting, running and failed, by queue."),
    "modora_process_memory_bytes": ("gauge", "Resident memory of each server process."),
    "modora_process_cpu_seconds_total": ("counter", "CPU time of each server process."),
}


class Metrics:
    """The numbers of this process. Thread-safe; an update costs a few microseconds."""

    def __init__(self, folder: str | os.PathLike[str] | None = None) -> None:
        self.folder = Path(folder) if folder else None
        self._lock = threading.Lock()
        self._entries: dict[tuple[str, ...], tuple[int, list[float]]] = {}
        self._used = 0
        self._full = False
        self._closed = False
        self._databases: set[str] = set()
        self._file: Any = None
        self._buffer: Any
        if self.folder is None:
            self._buffer = bytearray(SIZE)
        else:
            # (the workers of a free-threaded build are threads of one process)
            name = f"{os.getpid()}-{uuid.uuid4().hex[:8]}.metrics"
            self._file = (self.folder / name).open("w+b")
            self._file.truncate(SIZE)
            self._buffer = mmap.mmap(self._file.fileno(), SIZE)

    # ------------------------------------------------------------ writing
    def add(self, name: str, *labels: str, value: float = 1.0) -> None:
        """Add ``value`` to a number; ``labels`` are ``key, value, key, value …``."""
        with self._lock:
            self._add((name, *labels), 0, value, 1)

    def request(self, method: str, route: str, status: int, seconds: float, queries: int) -> None:
        """One request was answered."""
        with self._lock:
            self._add(("modora_http_requests_total", "method", method, "route", route,
                       "status", str(status)), 0, 1.0, 1)  # fmt: skip
            key = ("modora_http_request_seconds", "route", route)
            size = len(BUCKETS) + 3
            self._add(key, bisect_left(BUCKETS, seconds), 1.0, size)
            self._add(key, size - 2, seconds, size)
            self._add(key, size - 1, 1.0, size)
            if queries:
                self._add(("modora_http_queries_total", "route", route), 0, float(queries), 1)

    def _add(self, key: tuple[str, ...], index: int, value: float, size: int) -> None:
        if self._closed:
            return
        entry = self._entries.get(key)
        if entry is None:
            entry = self._entry(key, size)
            if entry is None:
                return
        at, numbers = entry
        numbers[index] += value
        struct.pack_into("<d", self._buffer, at + 8 * index, numbers[index])

    def _entry(self, key: tuple[str, ...], size: int) -> tuple[int, list[float]] | None:
        text = _SEP.join(key).encode()
        start = self._used
        at = (start + _HEAD.size + len(text) + 7) // 8 * 8  # the numbers are aligned
        end = at + 8 * size
        if end + _HEAD.size > SIZE:
            if not self._full:
                self._full = True
                _logger.warning("too many metrics: new ones are left out")
            return None
        self._buffer[start + _HEAD.size : start + _HEAD.size + len(text)] = text
        _HEAD.pack_into(self._buffer, start, len(text), size)  # last: now a reader sees it
        self._used = end
        entry = self._entries[key] = (at, [0.0] * size)
        return entry

    # ------------------------------------------------------------ databases
    def serves(self, name: str) -> None:
        """The process serves database ``name``: its jobs are counted from now on."""
        if name in self._databases:
            return
        self._databases.add(name)
        if self.folder is not None:
            (self.folder / f"{quote(name, safe='')}.database").touch()

    def databases(self) -> list[str]:
        """The names of the databases served by any of the processes."""
        if self.folder is None:
            return sorted(self._databases)
        return sorted(unquote(path.stem) for path in self.folder.glob("*.database"))

    # ------------------------------------------------------------ connections
    def watch(self, database: Database) -> None:
        """Count the connections of ``database`` in use and the waits for them."""
        engine = database.engine
        self.add("modora_db_connections_limit", value=database.capacity)

        def taken(*_: Any) -> None:
            self.add("modora_db_connections")

        def returned(*_: Any) -> None:
            self.add("modora_db_connections", value=-1)

        event.listen(engine, "checkout", taken)
        event.listen(engine, "checkin", returned)

        def waited(seconds: float, got: bool) -> None:
            self.add("modora_db_connection_waits_total")
            self.add("modora_db_connection_wait_seconds_total", value=seconds)
            if not got:
                self.add("modora_db_connection_refused_total")

        database.on_wait = waited

    def unwatch(self, database: Database) -> None:
        """``database`` was unloaded: its pool opens no more connections."""
        self.add("modora_db_connections_limit", value=-database.capacity)

    # ------------------------------------------------------------ reading
    def collect(self) -> dict[tuple[str, ...], list[float]]:
        """The numbers of all processes, added up, with the memory and CPU time of each."""
        total: dict[tuple[str, ...], list[float]] = {}
        alive: list[int] = [os.getpid()]
        if self.folder is None:
            _merge(total, _read(self._buffer), alive=True)
        else:
            for path in sorted(self.folder.glob("*.metrics")):
                pid = int(path.stem.split("-")[0])
                running = pid == os.getpid() or _alive(pid)
                if running and pid not in alive:
                    alive.append(pid)
                try:
                    data = path.read_bytes()
                except OSError:  # removed: the server stops
                    continue
                _merge(total, _read(data), alive=running)
        for pid in alive:
            usage = _usage(pid)
            if usage is not None:
                total["modora_process_memory_bytes", "pid", str(pid)] = [usage[0]]
                total["modora_process_cpu_seconds_total", "pid", str(pid)] = [usage[1]]
        total["modora_info", "version", __version__] = [1.0]
        return total

    def close(self) -> None:
        """The process ends: nothing of it is open any more."""
        with self._lock:
            if self._closed:
                return
            for key, (at, numbers) in self._entries.items():
                if DESCRIBED[key[0]][0] == "gauge":
                    struct.pack_into("<d", self._buffer, at, 0.0)
                    numbers[0] = 0.0
            self._closed = True
            if self._file is not None:
                self._buffer.close()
                self._file.close()


_JOBS = sa.table("sys_job", sa.column("queue"), sa.column("state"), sa.column("eta", sa.DateTime))


def count_jobs(total: dict[tuple[str, ...], list[float]], database: Database) -> None:
    """Add the jobs of ``database`` by queue: *waiting* (due), *scheduled* for later, *running*
    and *failed*."""
    state = sa.case(
        (_JOBS.c.state == "started", "running"), (_JOBS.c.state == "failed", "failed"),
        (_JOBS.c.eta > Datetime.now(), "scheduled"), else_="waiting",
    ).label("what")  # fmt: skip
    found = (
        sa.select(_JOBS.c.queue, state)
        .where(_JOBS.c.state.in_(["pending", "started", "failed"]))
        .subquery()
    )
    stmt = sa.select(found.c.queue, found.c.what, sa.func.count()).group_by(
        found.c.queue, found.c.what
    )
    with database.cursor() as cr:
        rows = cr.execute(stmt).all()
    for queue, what, count in map(tuple, rows):
        key = ("modora_jobs", "queue", queue or "", "state", what)
        total.setdefault(key, [0.0])[0] += count


def _read(data: Any) -> Iterator[tuple[tuple[str, ...], list[float]]]:
    at = 0
    while at + _HEAD.size <= len(data):
        length, size = _HEAD.unpack_from(data, at)
        if not length:
            return
        key = bytes(data[at + _HEAD.size : at + _HEAD.size + length]).decode()
        at = (at + _HEAD.size + length + 7) // 8 * 8
        yield tuple(key.split(_SEP)), list(struct.unpack_from(f"<{size}d", data, at))
        at += 8 * size


def _merge(
    total: dict[tuple[str, ...], list[float]],
    entries: Iterable[tuple[tuple[str, ...], list[float]]],
    *,
    alive: bool,
) -> None:
    for key, numbers in entries:
        if not alive and DESCRIBED[key[0]][0] == "gauge":
            continue
        found = total.setdefault(key, [0.0] * len(numbers))
        for index, number in enumerate(numbers):
            found[index] += number


def _alive(pid: int) -> bool:
    if os.name != "posix":
        return True  # a process that stops says so (close); one that was killed is not noticed
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def _usage(pid: int) -> tuple[float, float] | None:
    """Resident memory in bytes and CPU seconds of a process (Linux; elsewhere ``None``)."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        ticks, page = os.sysconf("SC_CLK_TCK"), os.sysconf("SC_PAGE_SIZE")
        return float(stat[21]) * page, (int(stat[11]) + int(stat[12])) / ticks
    except (OSError, ValueError, AttributeError, IndexError):
        return None


def render(numbers: Mapping[tuple[str, ...], list[float]]) -> str:
    """``numbers`` in the Prometheus text format."""
    by_name: dict[str, list[tuple[tuple[str, ...], list[float]]]] = {}
    for key, values in numbers.items():
        by_name.setdefault(key[0], []).append((key[1:], values))
    lines = []
    for name, (kind, text) in DESCRIBED.items():
        if name not in by_name:
            continue
        lines += [f"# HELP {name} {text}", f"# TYPE {name} {kind}"]
        for labels, values in sorted(by_name[name]):
            if kind != "histogram":
                lines.append(f"{name}{_labels(labels)} {_number(values[0])}")
                continue
            count = 0.0
            for bound, value in zip((*map(str, BUCKETS), "+Inf"), values, strict=False):
                count += value
                lines.append(f"{name}_bucket{_labels((*labels, 'le', bound))} {_number(count)}")
            lines.append(f"{name}_sum{_labels(labels)} {_number(values[-2])}")
            lines.append(f"{name}_count{_labels(labels)} {_number(values[-1])}")
    return "\n".join(lines) + "\n"


def _labels(labels: tuple[str, ...]) -> str:
    if not labels:
        return ""
    pairs = zip(labels[::2], labels[1::2], strict=True)
    return "{" + ",".join(f'{key}="{_escape(value)}"' for key, value in pairs) + "}"


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _number(value: float) -> str:
    return str(int(value)) if value == int(value) else repr(value)
