# SPDX-License-Identifier: Apache-2.0
"""The bus: notifications pushed to connected clients (ARCHITECTURE §9.6, PLAN P7.1).

Server code sends a message on a *channel*; clients subscribed to that channel over the
``/websocket`` connection (or polling ``/bus/poll``) receive it once the transaction commits::

    env["sys.bus"]._send(f"user:{user.id}", "notification", {"title": "Done"})

Messages sent in one transaction are inserted together just before it commits, and dropped
with it on rollback. On PostgreSQL the commit also sends ``NOTIFY sys_bus``, which wakes the
servers' bus threads at once; on SQLite they poll the table (:mod:`modora.bus`).

Channels are plain strings. A user may subscribe to ``user:<own id>``, ``company:<id>`` of their
companies and ``broadcast``; modules widen this by overriding :meth:`SysBus._check_channels`.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import timedelta
from typing import Any

import sqlalchemy as sa

from modora.db.listen import notify
from modora.orm import api, fields, models

NOTIFY_CHANNEL = "sys_bus"
"""PostgreSQL notification channel signalled when bus messages commit."""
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
                cr.execute(sa.insert(table), [{**row, "date": now} for row in rows])
                notify(cr, NOTIFY_CHANNEL)

            cr.precommit.add(flush)

    # ------------------------------------------------------------ receiving
    @api.private
    def _check_channels(self, channels: Sequence[str]) -> list[str]:
        """The ``channels`` the current user may subscribe to (override to allow more)."""
        uid = self.env.uid
        allowed = {f"user:{uid}", "broadcast"}
        user = self.env.user
        if "company_ids" in user._fields:
            allowed.update(f"company:{cid}" for cid in user.company_ids.ids)
        return [channel for channel in dict.fromkeys(channels) if channel in allowed]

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
        if last is None:
            return {"channels": allowed, "messages": [], "last": self.sudo()._last_id()}
        last = int(last)
        messages = self.sudo()._fetch(allowed, last)
        top = messages[-1]["id"] if messages else self.sudo()._last_id()
        return {"channels": allowed, "messages": messages, "last": max(last, top)}

    @api.private
    def _last_id(self) -> int:
        table = self._sa_table
        return int(self.env.cr.execute(sa.select(sa.func.max(table.c.id))).scalar() or 0)

    # ------------------------------------------------------------ maintenance
    @api.private
    def _gc(self, max_age: timedelta = MAX_AGE) -> int:
        """Delete messages older than ``max_age``; returns how many."""
        table = self._sa_table
        limit = fields.Datetime.now() - max_age
        result = self.env.cr.execute(sa.delete(table).where(table.c.date < limit))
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
