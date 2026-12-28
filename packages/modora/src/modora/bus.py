# SPDX-License-Identifier: Apache-2.0
"""Delivering bus messages (``sys.bus``) to subscribers in this process (PLAN P7.1).

One :class:`BusHub` per database runs a background thread while it has subscribers. The
thread waits on a :class:`~modora.db.listen.Listener` (``LISTEN sys_bus`` on PostgreSQL, a
short poll on SQLite), reads the messages committed since its last read, and calls the
callback of every subscriber following their channel. The WebSocket endpoint of the HTTP
server (:mod:`modora.http.server`) subscribes one callback per connection.

The hub also keeps ``sys_presence`` (who is online or away,
:mod:`modora.addons.base.models.sys_presence`) from the connections that say so, and takes a
channel away from the users of a ``sys.bus/revoke`` message, so someone removed from a
conversation stops receiving it at once.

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
from modora.presence import BEAT, beat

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

SILENT_AFTER = 180.0
"""Seconds without a word from a connection after which its user no longer counts as present
(a computer put to sleep closes nothing)."""

Callback = Callable[[list[dict[str, Any]]], None]


class Subscription:
    """The channels one subscriber follows; :meth:`update` changes them, :meth:`close` ends."""

    def __init__(
        self, hub: BusHub, channels: Iterable[str], callback: Callback, uid: int | None = None
    ) -> None:
        self.hub = hub
        self.channels = frozenset(channels)
        self.callback = callback
        self.uid = uid
        self.presence: str | None = None
        self.looking = False
        self.heard = 0.0

    def update(self, channels: Iterable[str]) -> None:
        self.channels = frozenset(channels)

    def tell(self, presence: str, looking: bool | None = None) -> None:
        """What the user of this connection does: ``online`` or ``away`` (repeated now and
        then: see :data:`SILENT_AFTER`), and whether they have the page in front of them (as
        long as they are online, when it does not say)."""
        looking = presence == "online" and looking is not False
        changed = (presence, looking) != (self.presence, self.looking)
        self.presence, self.looking, self.heard = presence, looking, time.monotonic()
        if changed and self.uid is not None:
            self.hub._presence_changed()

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
        self.revocations = 0
        """Counts the revocations seen: channels checked before one must be checked again."""
        self._beat_at = 0.0
        self._presence_told = False
        self._looking: set[int] = set()  # who looked at a page of this process at the last beat

    # ------------------------------------------------------------ subscribers
    def subscribe(
        self, channels: Iterable[str], callback: Callback, uid: int | None = None
    ) -> Subscription:
        """Call ``callback(messages)`` (in the hub thread) for messages on ``channels``;
        ``uid`` is the user they are for."""
        subscription = Subscription(self, channels, callback, uid)
        with self._lock:
            self._subscriptions.add(subscription)
            if self._thread is None or not self._thread.is_alive():
                self._start()
        return subscription

    def _unsubscribe(self, subscription: Subscription) -> None:
        with self._lock:
            self._subscriptions.discard(subscription)
            if subscription.looking and subscription.uid is not None:
                self._presence_told = True  # the page was closed: their devices are told now
                if self._listener is not None:
                    self._listener.wake()
            if not self._subscriptions and self._listener is not None:
                self._listener.wake()  # the thread notices it has nobody left and ends

    def _presence_changed(self) -> None:
        """Somebody arrived or went away: tell the others now, not at the next beat."""
        with self._lock:
            self._presence_told = True
            if self._listener is not None:
                self._listener.wake()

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
                    # who closed the last page is written before the thread ends
                    if self._stopping or not (self._subscriptions or self._looking):
                        self._thread = None
                        return
                # listen first: a message committed between the read and the first LISTEN (or the
                # one after a lost connection) would wait for the next poll, seconds later
                listener.open()
                try:
                    self.poll()
                except Exception:
                    _logger.exception("reading the bus of %s failed", self.database.name)
                    time.sleep(min(self.interval, 1.0))
                self._keep_presence()
                until_beat = self._beat_at + self._beat_every() - time.monotonic()
                listener.wait(max(0.05, min(self.interval, until_beat)))
        finally:
            listener.close()

    def _beat_every(self) -> float:
        return 1.0 if self._presence_told else BEAT

    def _keep_presence(self) -> None:
        """Write who is connected here, every :data:`BEAT` seconds and when it changed (at
        most once a second)."""
        now = time.monotonic()
        if now - self._beat_at < self._beat_every():
            return
        with self._lock:
            self._presence_told = False
            heard = [
                (s.uid, s.presence, s.looking)
                for s in self._subscriptions
                if s.uid is not None and s.presence and now - s.heard < SILENT_AFTER
            ]
        self._beat_at = now
        here = {uid for uid, _presence, _looking in heard if uid is not None}
        active = {uid for uid, presence, _ in heard if uid is not None and presence == "online"}
        looking = {uid for uid, _presence, looks in heard if uid is not None and looks}
        # kept also when the write fails: what is not taken back runs out by itself
        left, self._looking = self._looking - looking, looking
        try:
            beat(self.database, here, active, looking, left)
        except SQLAlchemyError:  # a busy SQLite file, or a database not upgraded yet
            _logger.debug("presence of %s not written", self.database.name, exc_info=True)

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
        from modora.addons.base.models.sys_bus import REVOKE

        start = 0
        for index, message in enumerate(fresh):
            if message["channel"] == REVOKE:
                self._dispatch(fresh[start:index], subscriptions)
                self._revoke(message["payload"] or {}, subscriptions)
                start = index + 1
        self._dispatch(fresh[start:], subscriptions)
        return len(fresh)

    def _dispatch(self, messages: list[dict[str, Any]], subscriptions: list[Subscription]) -> None:
        for subscription in subscriptions if messages else ():
            mine = [m for m in messages if m["channel"] in subscription.channels]
            if mine:
                try:
                    subscription.callback(mine)
                except Exception:
                    _logger.exception("a bus subscriber failed")

    def _revoke(self, payload: dict[str, Any], subscriptions: list[Subscription]) -> None:
        self.revocations += 1
        users, channel = set(payload.get("uids") or ()), payload.get("channel")
        for subscription in subscriptions:
            if subscription.uid in users and channel in subscription.channels:
                subscription.channels -= {channel}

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

    def busy(self, database: Database) -> bool:
        """Whether somebody has a live connection to ``database``."""
        with self._lock:
            hub = self._hubs.get(id(database))
        return hub is not None and bool(hub._subscriptions)

    def forget(self, database: Database) -> None:
        """End the hub of a database that is unloaded."""
        with self._lock:
            hub = self._hubs.pop(id(database), None)
        if hub is not None:
            hub.stop()

    def close(self) -> None:
        with self._lock:
            hubs = list(self._hubs.values())
            self._hubs.clear()
        for hub in hubs:
            hub.stop()
