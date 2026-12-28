# SPDX-License-Identifier: Apache-2.0
"""Presence: which users have the web client open, and use it (P17.5).

A page says ``online`` or ``away`` on its bus connection. Each server process writes who is
connected to it every :data:`modora.presence.BEAT` seconds (:class:`modora.bus.BusHub`), all
in one statement, and whoever writes next also finds the users whose last sign is older than
:data:`GRACE`: so nothing has to say goodbye, and a process that died leaves nobody online. A
user with several pages is online while one of them is in use. Changes are told on the bus
channel ``presence`` as ``{user id: state}``.

Being online lasts a little longer than the page, so that nobody flickers. Whether somebody has
Modora in front of them right now is another question (``looking``): it ends as soon as they turn
to another window, hide the page or close it, and decides whether their devices are told at once.
"""

from __future__ import annotations

from collections.abc import Collection

from modora.orm import api, fields, models
from modora.presence import GRACE

STATES = [("online", "Online"), ("away", "Away"), ("offline", "Offline")]


class SysPresence(models.Model):
    _name = "sys.presence"
    _description = "Presence"
    _log_access = False
    _rec_name = "state"

    user_id = fields.Many2one("auth.user", string="User", required=True, ondelete="cascade")
    state = fields.Selection(STATES, required=True, default="offline")
    seen = fields.Datetime(help="Last sign of an open page.")
    used = fields.Datetime(help="Last sign of a page in use.")
    looking = fields.Boolean(help="Their pages said last that one is in front of them.")

    _user_unique = models.UniqueIndex("user_id")

    @api.model
    @api.readonly
    @api.tool(listed=True)
    def who(self) -> dict[str, str]:
        """Who is online or away now: ``{user id: state}`` (the others are offline)."""
        since = fields.Datetime.now() - GRACE
        rows = self.search_read(
            [("state", "!=", "offline"), ("seen", ">=", since)], ["user_id", "state"]
        )
        return {str(row["user_id"]): row["state"] for row in rows}

    @api.private
    def _looking(self, user_ids: Collection[int]) -> set[int]:
        """Those of ``user_ids`` who have a page of Modora in front of them now."""
        since = fields.Datetime.now() - GRACE
        rows = self.sudo().search_read(
            [("user_id", "in", list(user_ids)), ("looking", "=", True), ("used", ">=", since)],
            ["user_id"],
        )
        return {row["user_id"] for row in rows}
