# SPDX-License-Identifier: Apache-2.0
"""Waiting for database notifications: ``LISTEN`` on PostgreSQL, polling on SQLite.

A :class:`Listener` lets a background thread sleep until something changed in the database::

    listener = Listener(database, "sys_bus", interval=0.5)
    while running:
        listener.wait(timeout)   # True when woken by a NOTIFY, False after the timeout
        ...read what changed...

On PostgreSQL the listener holds a connection of its own in autocommit mode and wakes as soon
as a transaction that ran ``NOTIFY <channel>`` (or ``pg_notify``) commits. SQLite has no
notifications: :meth:`wait` sleeps for ``interval`` seconds (or until :meth:`wake`), so callers
poll. Either way, callers must re-read the database after each wait: a notification only says
"look again", which also makes a lost or coalesced notification harmless.
"""

from __future__ import annotations

import logging
import threading
from typing import Any

import sqlalchemy as sa

from modora.db.cursor import Cursor, Database

__all__ = ["Listener", "is_alive", "notify"]

_logger = logging.getLogger(__name__)


def notify(cr: Cursor, channel: str, payload: str = "") -> None:
    """Send ``NOTIFY channel`` on PostgreSQL when ``cr`` commits (nothing on SQLite)."""
    if cr.dialect == "postgresql":
        cr.execute(sa.select(sa.func.pg_notify(channel, payload)))


_KEEPALIVE = (
    "SET tcp_keepalives_idle = 10; SET tcp_keepalives_interval = 5; "
    "SET tcp_keepalives_count = 3; SET tcp_user_timeout = 25000"
)
"""The server notices within half a minute that a machine is gone without a word."""


def is_alive(cr: Cursor, name: str) -> bool:
    """Whether a :class:`Listener` holds the name ``alive=name`` (PostgreSQL)."""
    key = sa.func.hashtextextended(name, 0)
    free = cr.execute(sa.select(sa.func.pg_try_advisory_xact_lock_shared(key))).scalar()
    return not free


class Listener:
    """Sleeps until a notification on ``channel`` arrives (PostgreSQL) or ``interval`` passes.

    Use it from one thread; :meth:`wake` may be called from any thread.

    With ``alive``, the connection holds an advisory lock on that name for as long as it lasts, so
    that others see (:func:`is_alive`) when the process, its machine or the network to it is gone:
    PostgreSQL then closes the connection. ``holds`` says whether it does now.
    """

    def __init__(
        self, database: Database, channel: str, *, interval: float = 1.0, alive: str | None = None
    ) -> None:
        if not channel.isidentifier():
            raise ValueError(f"invalid notification channel: {channel!r}")
        self.database = database
        self.channel = channel
        self.interval = interval
        self.alive = alive
        self.holds = False
        self._event = threading.Event()
        self._raw: Any = None  # the pooled DBAPI connection that listens (PostgreSQL)

    @property
    def notifies(self) -> bool:
        """Whether this database delivers notifications (PostgreSQL)."""
        return self.database.dialect == "postgresql"

    def _connection(self) -> Any:
        if self._raw is None:
            from psycopg import sql as pg_sql

            raw = self.database.engine.raw_connection()
            conn = raw.driver_connection
            assert conn is not None
            conn.rollback()
            conn.autocommit = True
            conn.execute(pg_sql.SQL("LISTEN {}").format(pg_sql.Identifier(self.channel)))
            self._raw = raw
            if self.alive is not None:
                conn.execute(_KEEPALIVE)
                conn.execute("SELECT pg_advisory_lock(hashtextextended(%s, 0))", [self.alive])
                self.holds = True
        return self._raw.driver_connection

    def open(self) -> None:
        """Connect now, unless connected, rather than at the next :meth:`wait` (errors are
        left to that): call it before reading, so that nothing committed after is missed."""
        if self.notifies:
            try:
                self._connection()
            except Exception:
                _logger.debug("listening on %s failed", self.channel, exc_info=True)
                self._drop()

    def wait(self, timeout: float | None = None) -> bool:
        """Block until notified, woken or ``timeout`` (default ``interval``) seconds passed.

        Returns ``True`` when a notification (or :meth:`wake`) ended the wait.
        """
        timeout = self.interval if timeout is None else timeout
        if self._event.is_set():
            self._event.clear()
            return True
        if not self.notifies:
            woken = self._event.wait(timeout)
            self._event.clear()
            return woken
        try:
            conn = self._connection()
            # wake() cannot interrupt the driver wait, so wait in slices
            remaining = timeout
            while remaining > 0:
                step = min(remaining, 0.25)
                # notifications that arrive meanwhile wake the next wait: one more read
                for _ in conn.notifies(timeout=step, stop_after=1):
                    return True
                if self._event.is_set():
                    self._event.clear()
                    return True
                remaining -= step
            return False
        except Exception:
            _logger.warning("listening on %s failed; reconnecting", self.channel, exc_info=True)
            self._drop()
            woken = self._event.wait(min(timeout, self.interval))
            self._event.clear()
            return woken

    def wake(self) -> None:
        """End the current (or next) :meth:`wait` early."""
        self._event.set()

    def _drop(self) -> None:
        raw, self._raw = self._raw, None
        self.holds = False
        if raw is not None:
            try:
                raw.invalidate()  # never hand a listening connection back to the pool
            except Exception:
                _logger.debug("closing the listening connection failed", exc_info=True)

    def close(self) -> None:
        """Stop listening and close the connection."""
        self._drop()
