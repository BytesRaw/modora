# SPDX-License-Identifier: Apache-2.0
"""The bus: notifications pushed to connected clients (ARCHITECTURE §9.6, PLAN P7.1).

Server code sends a message on a *channel*; clients subscribed to that channel over the
``/websocket`` connection (or polling ``/bus/poll``) receive it once the transaction commits::

    env["sys.bus"]._send(f"user:{user.id}", "notification", {"title": "Done"})

Messages sent in one transaction are inserted together just before it commits, and dropped
with it on rollback. On PostgreSQL the commit also sends ``NOTIFY sys_bus``, which wakes the
servers' bus threads at once; on SQLite they poll the table (:mod:`modora.bus`).

Channels are plain strings. A user may subscribe to ``user:<own id>``, ``company:<id>`` of their
companies, ``broadcast``, ``presence`` (who is online, :mod:`.sys_presence`), ``records:<model>`` (records changed) of the models they read and
``record:<model>:<id>`` (who has it open) of the records they read; modules widen this by overriding :meth:`SysBus._check_channels`.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import timedelta
from typing import Any

import sqlalchemy as sa

from modora.exceptions import AccessError, MissingError
from modora.orm import api, fields, models
from modora.presence import CHANNEL as PRESENCE_CHANNEL

NOTIFY_CHANNEL = "sys_bus"
"""PostgreSQL notification channel signalled when bus messages commit."""
REVOKE = "sys.bus/revoke"
"""Channel read by the servers only (:class:`modora.bus.BusHub`), see :meth:`SysBus._revoke`."""
PRESENCE = ("open", "here", "closed")
"""What a page says about a record in :meth:`SysBus.announce`."""
MAX_AGE = timedelta(hours=1)
"""Messages older than this are deleted by :meth:`SysBus._gc` (clients catch up within it)."""


class SysBus(models.Model):
    _name = "sys.bus"
    _description = "Bus message"
    _order = "id"
    _log_access = False

    channel = fields.Char(required=True, index=True)
    message = fields.Json(help='{"type": ..., "payload": ...}')
    date = fields.Datetime(required=True, index=True)

    # ------------------------------------------------------------ sending
    @api.private
    def _send(self, channel: str, type: str, payload: Any = None) -> None:
        """Send ``{"type", "payload"}`` on ``channel`` when the transaction commits."""
        self._send_many([(channel, type, payload)])

    @api.private
    def _send_many(self, messages: Iterable[tuple[str, str, Any]]) -> None:
        """Send several ``(channel, type, payload)`` messages when the transaction commits."""
        cr = self.env.cr
        pending: list[dict[str, Any]] = cr.precommit.data.setdefault("sys.bus", [])
        for channel, type_, payload in messages:
            pending.append(
                {"channel": str(channel), "message": {"type": type_, "payload": payload}}
            )
        if pending:
            table = self._sa_table

            def flush() -> None:
                rows = cr.precommit.data.pop("sys.bus", [])
                if not rows:
                    return
                now = fields.Datetime.now()
                stmt = sa.insert(table)
                if cr.dialect == "postgresql":  # told in the same statement, on commit
                    stmt = stmt.returning(sa.func.pg_notify(NOTIFY_CHANNEL, ""))
                cr.execute(stmt, [{**row, "date": now} for row in rows])

            cr.precommit.add(flush)

    @api.private
    def _revoke(self, user_ids: Iterable[int], channel: str) -> None:
        """Take ``channel`` away from the open connections of these users when the transaction
        commits: what follows on it no longer reaches them (messages sent before do)."""
        ids = sorted(set(user_ids))
        if ids:
            self._send(REVOKE, "revoke", {"uids": ids, "channel": channel})

    # ------------------------------------------------------------ receiving
    @api.private
    def _check_channels(self, channels: Sequence[str]) -> list[str]:
        """The ``channels`` the current user may subscribe to (override to allow more)."""
        uid = self.env.uid
        allowed = {f"user:{uid}", "broadcast"}
        if self.env["sys.presence"]._access_info("read")[0]:
            allowed.add(PRESENCE_CHANNEL)
        user = self.env.user
        if "company_ids" in user._fields:
            allowed.update(f"company:{cid}" for cid in user.company_ids.ids)
        return [
            channel for channel in dict.fromkeys(channels)
            if channel in allowed or self._reads_channel(channel)
        ]  # fmt: skip

    @api.private
    def _reads_channel(self, channel: str) -> bool:
        """Whether the channel is about records the user may read: ``records:<model>`` tells
        that records of a model changed, ``record:<model>:<id>`` who has one open."""
        kind, _, rest = channel.partition(":")
        if kind == "records":
            return rest in self.env.registry.followed and self.env[rest]._access_info("read")[0]
        if kind == "record":
            model, _, res_id = rest.rpartition(":")
            return res_id.isdigit() and self._reads_record(model, int(res_id))
        return False

    @api.private
    def _reads_record(self, model: str, res_id: int) -> bool:
        if model not in self.env.registry or self.env.registry[model]._abstract:
            return False
        record = self.env[model].browse(res_id)
        try:
            record.check_access("read")
        except (AccessError, MissingError):
            return False
        # under a record rule the check has just found it
        return record._access_info("read")[1] is not None or bool(record.exists())

    def announce(self, model: str, res_id: int, state: str) -> bool:
        """Tell who else has a record open what this page does with it: ``open`` (they answer
        with ``here``), ``here`` or ``closed``. False when the user may not read the record."""
        if state not in PRESENCE:
            raise ValueError(f"unknown state {state!r} (use {', '.join(PRESENCE)})")
        if type(res_id) is not int or not self._reads_record(str(model), res_id):
            return False
        self._announce([f"record:{model}:{res_id}"], state)
        return True

    @api.private
    def _announce(self, channels: Iterable[str], state: str) -> None:
        """Say ``state`` on ``channels`` of records the user is known to read."""
        payload = {"uid": self.env.uid, "name": self.env.user.sudo().display_name, "state": state,
                   "client": self.env.cr.client}  # fmt: skip
        for channel in channels:
            self._send(channel, "record/presence", payload)

    @api.private
    def _fetch(self, channels: Sequence[str], last: int, limit: int = 1000) -> list[dict[str, Any]]:
        """Messages after id ``last`` on ``channels`` (at most ``limit``), oldest first."""
        if not channels:
            return []
        table = self._sa_table
        stmt = (
            sa.select(table.c.id, table.c.channel, table.c.message)
            .where(table.c.id > last, table.c.channel.in_(list(channels)))
            .order_by(table.c.id)
            .limit(limit)
        )
        return [message_dict(row) for row in self.env.cr.execute(stmt).all()]

    def poll(self, channels: Sequence[str], last: int | None = None) -> dict[str, Any]:
        """The messages after id ``last`` on the ``channels`` the user may follow, and the
        id to send back as ``last`` next time. Without ``last`` (``None``) polling starts from
        now: no messages, only the current id."""
        allowed = self._check_channels(list(channels))
        messages, top = self._since(allowed, last)
        return {"channels": allowed, "messages": messages, "last": top}

    @api.private
    def _since(self, channels: Sequence[str], last: int | None) -> tuple[list[dict[str, Any]], int]:
        """The messages after ``last`` on ``channels`` and the last id (see :meth:`poll`)."""
        if last is None:
            return [], self.sudo()._last_id()
        messages = self.sudo()._fetch(channels, int(last))
        top = messages[-1]["id"] if messages else self.sudo()._last_id()
        return messages, max(int(last), top)

    @api.private
    def _last_id(self) -> int:
        table = self._sa_table
        return int(self.env.cr.execute(sa.select(sa.func.max(table.c.id))).scalar() or 0)

    # ------------------------------------------------------------ maintenance
    @api.private
    def _gc(self, max_age: timedelta = MAX_AGE) -> int:
        """Delete messages older than ``max_age``; returns how many. The last one stays: SQLite
        would give its number to the next message, which pages take for one they have seen."""
        table = self._sa_table
        limit = fields.Datetime.now() - max_age
        result = self.env.cr.execute(
            sa.delete(table).where(table.c.date < limit, table.c.id < self._last_id())
        )
        return int(result.rowcount or 0)  # type: ignore[attr-defined]


def message_dict(row: Any) -> dict[str, Any]:
    """The client form of a bus row: ``{"id", "channel", "type", "payload"}``."""
    message = row.message if isinstance(row.message, dict) else {}
    return {
        "id": row.id,
        "channel": row.channel,
        "type": message.get("type"),
        "payload": message.get("payload"),
    }
