# SPDX-License-Identifier: Apache-2.0
"""Delivering bus messages (``sys.bus``) to subscribers in this process (PLAN P7.1).

One :class:`BusHub` per database runs a background thread while it has subscribers. The
thread waits on a :class:`~modora.db.listen.Listener` (``LISTEN sys_bus`` on PostgreSQL, a
short poll on SQLite), reads the messages committed since its last read, and calls the
callback of every subscriber following their channel. The WebSocket endpoint of the HTTP
server (:mod:`modora.http.server`) subscribes one callback per connection.

Ids are taken when transactions insert their messages, just before they commit, so a message
can become visible after one with a higher id. Each read therefore also looks again at the
last few seconds of messages and skips the ids it already delivered.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterable
from datetime import timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.exc import SQLAlchemyError

from modora.db import Database
from modora.db.listen import Listener
from modora.orm.fields import Datetime

__all__ = ["BusHub", "BusHubs", "Subscription"]

_logger = logging.getLogger(__name__)

NOTIFY_CHANNEL = "sys_bus"
WINDOW = timedelta(seconds=5)
"""How far back each read looks for messages committed out of id order."""

_TABLE = sa.table(
    "sys_bus",
    sa.column("id", sa.Integer()),
    sa.column("channel", sa.String()),
    sa.column("message", sa.JSON()),
    sa.column("date", sa.DateTime()),
)

Callback = Callable[[list[dict[str, Any]]], None]


class Subscription:
    """The channels one subscriber follows; :meth:`update` changes them, :meth:`close` ends."""

    def __init__(self, hub: BusHub, channels: Iterable[str], callback: Callback) -> None:
        self.hub = hub
        self.channels = frozenset(channels)
        self.callback = callback

    def update(self, channels: Iterable[str]) -> None:
        self.channels = frozenset(channels)

    def close(self) -> None:
        self.hub._unsubscribe(self)


class BusHub:
    """Reads the bus of one database and calls the subscribers of each message's channel."""

    def __init__(self, database: Database, *, interval: float | None = None) -> None:
        self.database = database
        pg = database.dialect == "postgresql"
        # PostgreSQL wakes on NOTIFY and only polls as a safety net
        self.interval = interval if interval is not None else (10.0 if pg else 0.5)
        self._lock = threading.Lock()
        self._subscriptions: set[Subscription] = set()
        self._thread: threading.Thread | None = None
        self._listener: Listener | None = None
        self._stopping = False
        self._last = 0
        self._delivered: dict[int, float] = {}  # recently delivered ids → when

    # ------------------------------------------------------------ subscribers
    def subscribe(self, channels: Iterable[str], callback: Callback) -> Subscription:
        """Call ``callback(messages)`` (in the hub thread) for messages on ``channels``."""
        subscription = Subscription(self, channels, callback)
        with self._lock:
            self._subscriptions.add(subscription)
            if self._thread is None or not self._thread.is_alive():
                self._start()
        return subscription

    def _unsubscribe(self, subscription: Subscription) -> None:
        with self._lock:
            self._subscriptions.discard(subscription)
            if not self._subscriptions and self._listener is not None:
                self._listener.wake()  # the thread notices it has nobody left and ends

    def _start(self) -> None:
        self._stopping = False
        self._listener = Listener(self.database, NOTIFY_CHANNEL, interval=self.interval)
        self._last = self._max_id()
        thread = threading.Thread(
            target=self._run, name=f"modora-bus-{self.database.name}", daemon=True
        )
        self._thread = thread
        thread.start()

    def stop(self) -> None:
        """Stop the thread (subscribers stay registered but get nothing more)."""
        with self._lock:
            self._stopping = True
            listener, thread = self._listener, self._thread
        if listener is not None:
            listener.wake()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5)

    # ------------------------------------------------------------ the thread
    def _run(self) -> None:
        listener = self._listener
        assert listener is not None
        try:
            while True:
                with self._lock:
                    if self._stopping or not self._subscriptions:
                        self._thread = None
                        return
                try:
                    self.poll()
                except Exception:
                    _logger.exception("reading the bus of %s failed", self.database.name)
                    time.sleep(min(self.interval, 1.0))
                listener.wait()
        finally:
            listener.close()

    def poll(self) -> int:
        """Read new messages and dispatch them now; returns how many were dispatched."""
        since = Datetime.now() - WINDOW
        stmt = (
            sa.select(_TABLE.c.id, _TABLE.c.channel, _TABLE.c.message)
            .where(sa.or_(_TABLE.c.id > self._last, _TABLE.c.date >= since))
            .order_by(_TABLE.c.id)
        )
        with self.database.engine.connect() as conn:
            rows = conn.execute(stmt).fetchall()
        now = time.monotonic()
        horizon = now - 2 * WINDOW.total_seconds()
        self._delivered = {i: t for i, t in self._delivered.items() if t > horizon}
        from modora.addons.base.models.sys_bus import message_dict

        fresh = [message_dict(row) for row in rows if row.id not in self._delivered]
        if not fresh:
            return 0
        for message in fresh:
            self._delivered[message["id"]] = now
            self._last = max(self._last, message["id"])
        with self._lock:
            subscriptions = list(self._subscriptions)
        for subscription in subscriptions:
            mine = [m for m in fresh if m["channel"] in subscription.channels]
            if mine:
                try:
                    subscription.callback(mine)
                except Exception:
                    _logger.exception("a bus subscriber failed")
        return len(fresh)

    def _max_id(self) -> int:
        try:
            with self.database.engine.connect() as conn:
                return int(conn.execute(sa.select(sa.func.max(_TABLE.c.id))).scalar() or 0)
        except SQLAlchemyError:  # no bus table (yet)
            return 0


class BusHubs:
    """The hubs of the databases a process serves, created on first use."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hubs: dict[int, BusHub] = {}

    def get(self, database: Database) -> BusHub:
        with self._lock:
            hub = self._hubs.get(id(database))
            if hub is None or hub.database is not database:
                hub = self._hubs[id(database)] = BusHub(database)
            return hub

    def close(self) -> None:
        with self._lock:
            hubs = list(self._hubs.values())
            self._hubs.clear()
        for hub in hubs:
            hub.stop()
