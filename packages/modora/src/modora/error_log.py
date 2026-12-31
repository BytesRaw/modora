# SPDX-License-Identifier: Apache-2.0
"""Errors kept in their database, for *Errors* in Settings (``sys.error``, PLAN P18.9).

Whatever goes wrong is already written to the server log: a request that failed, a job, an
action, an error of the browser. :class:`ErrorLogHandler` listens there (the logger
``modora``), so nothing has to report an error twice, and keeps the records at ``ERROR``,
and those of the browser, in the database they are about: that of the thread's request, or
of :func:`origin`.

The failed transaction is over and nobody should wait for this, so a thread of its own
writes them, equal ones as one row with a count. Losing one is better than a second error: it
gives up quietly, and the server log has everything.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa

if TYPE_CHECKING:
    from modora.orm import Registry

__all__ = ["ErrorLogHandler", "flush", "install", "origin"]

CLIENT = "modora.client"
MAX_WAITING = 500  # different errors waiting to be written
MAX_STORED = 2000  # different errors kept in a database
_PAUSE = 0.5  # seconds in which equal errors are gathered
_TEXT = 20_000
_NUMBER = re.compile(r"\d+")


@dataclass(frozen=True, slots=True)
class Origin:
    """What the current thread works on, when it is no request."""

    registry: Registry
    source: str
    place: str


_origin: ContextVar[Origin | None] = ContextVar("modora.error_log.origin", default=None)


@contextmanager
def origin(registry: Registry, source: str, place: str) -> Iterator[None]:
    """Errors logged inside are of ``registry``'s database (``source``: ``job``)."""
    token = _origin.set(Origin(registry, source, place))
    try:
        yield
    finally:
        _origin.reset(token)


@dataclass(slots=True)
class _Entry:
    registry: Any
    values: dict[str, Any]
    count: int = 1


def _clip(text: str, size: int = _TEXT) -> str:
    text = text.replace("\0", "")
    # the end of a traceback says what went wrong
    return text if len(text) <= size else "…" + text[-size:]


def _describe(record: logging.LogRecord) -> dict[str, Any]:
    """The columns of ``sys.error`` telling what ``record`` is about."""
    exc = record.exc_info[1] if record.exc_info else None
    if exc is not None:
        frames = traceback.extract_tb(exc.__traceback__)
        kind, message = type(exc).__name__, str(exc)
        text = "".join(traceback.format_exception(exc))
        same = [kind, *(f"{frame.filename}:{frame.name}" for frame in frames)]
        module = line = None
        for frame, number in traceback.walk_tb(exc.__traceback__):
            package = str(frame.f_globals.get("__name__") or "").split(".")
            if package[:2] == ["modora", "addons"] and len(package) > 2:
                module, code = package[2], frame.f_code
                line = f"{Path(code.co_filename).name}, line {number}, in {code.co_name}"
        if line is None and frames:
            last = frames[-1]
            line = f"{Path(last.filename).name}, line {last.lineno}, in {last.name}"
    else:
        text = record.getMessage()
        first, _, rest = text.partition("\n")
        kind, message, module, line = None, getattr(record, "said", "") or first, None, None
        # a message names records and times: equal but for the numbers is the same error
        same = [record.name, _NUMBER.sub("#", first), _NUMBER.sub("#", rest.partition("\n")[0])]
    return {
        "kind": kind, "message": _clip(message, 2000), "traceback": _clip(text),
        "module": module, "line": line,
        "fingerprint": hashlib.sha256("\n".join(same).encode()).hexdigest(),
    }  # fmt: skip


class ErrorLogHandler(logging.Handler):
    """Keeps the errors logged in this process in their databases."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self._changed = threading.Condition()
        self._waiting: dict[tuple[int, str], _Entry] = {}
        self._writing = False
        self._thread: threading.Thread | None = None

    def emit(self, record: logging.LogRecord) -> None:
        if record.levelno < logging.ERROR and record.name != CLIENT:
            return
        if threading.current_thread() is self._thread:
            return
        try:
            self._keep(record)
        except Exception:  # never a second error out of the first
            self.handleError(record)

    def _keep(self, record: logging.LogRecord) -> None:
        from modora.http.request import current_request
        from modora.http.server import shown_path

        req, at = current_request.get(), _origin.get()
        if at is not None:
            registry, source, place, uid = at.registry, at.source, at.place, None
        elif req is not None and req.registry is not None:
            registry, source, uid = req.registry, "server", req.uid
            place = f"{req.method} {shown_path(req.path)}"
        else:
            return
        if "sys.error" not in registry:
            return
        values = _describe(record)
        if record.name == CLIENT:
            source = "client"
            place = getattr(record, "page", None) or place
        values.update(source=source, place=_clip(place, 300), user_id=uid,
                      last_date=datetime.fromtimestamp(record.created, UTC).replace(tzinfo=None))  # fmt: skip
        key = (id(registry.database), values["fingerprint"])
        with self._changed:
            entry = self._waiting.get(key)
            if entry is not None:
                entry.count += 1
                entry.values = values
                return
            if len(self._waiting) >= MAX_WAITING:
                return
            self._waiting[key] = _Entry(registry, values)
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="modora-errors", daemon=True)
                self._thread.start()
            self._changed.notify_all()

    def _run(self) -> None:
        while True:
            with self._changed:
                while not self._waiting:
                    if not self._changed.wait(timeout=30) and not self._waiting:
                        self._thread = None  # quiet: the next error starts another
                        return
                self._changed.wait(timeout=_PAUSE)
                entries, self._waiting = self._waiting, {}
                self._writing = True
            try:
                for entry in entries.values():
                    try:
                        _write(entry)
                    except Exception as exc:
                        logging.getLogger(__name__).debug("an error was not kept: %r", exc)
            finally:
                with self._changed:
                    self._writing = False
                    self._changed.notify_all()

    def flush(self) -> None:
        """Wait (a few seconds at most) until everything logged so far is written."""
        with self._changed:
            self._changed.notify_all()
            self._changed.wait_for(lambda: not self._waiting and not self._writing, timeout=5)


def _write(entry: _Entry) -> None:
    table = entry.registry["sys.error"]._sa_table
    values, now = dict(entry.values), entry.values["last_date"]
    cr = entry.registry.cursor(immediate=True)
    try:
        known = sa.update(table).where(table.c.fingerprint == values["fingerprint"]).values(
            **values, count=table.c.count + entry.count, active=True, write_date=now,
        )  # fmt: skip
        if not cr.execute(known).rowcount:
            stored = cr.execute(sa.select(sa.func.count()).select_from(table)).scalar() or 0
            if stored >= MAX_STORED:
                return
            cr.execute(sa.insert(table).values(
                **values, count=entry.count, active=True, first_date=now, create_date=now,
                write_date=now,
            ))  # fmt: skip
        cr.commit()
    finally:
        cr.close()


def install() -> ErrorLogHandler:
    """The handler of this process, listening from now on. Safe to call more than once."""
    logger = logging.getLogger("modora")
    found = next((one for one in logger.handlers if isinstance(one, ErrorLogHandler)), None)
    if found is None:
        found = ErrorLogHandler()
        logger.addHandler(found)
    return found


def flush() -> None:
    """Write what waits, e.g. before the process ends."""
    for handler in logging.getLogger("modora").handlers:
        if isinstance(handler, ErrorLogHandler):
            handler.flush()
