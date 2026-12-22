# SPDX-License-Identifier: Apache-2.0
"""Who is in a room, and what each of them read and wants to hear about."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from modora.orm import api, fields, models

ROLES = [("owner", "Owner"), ("member", "Member")]
NOTIFY = [("all", "All messages"), ("mentions", "Mentions"), ("none", "Nothing")]


class DiscussMember(models.Model):
    _name = "discuss.member"
    _description = "Member of a room"
    _order = "id"
    _rec_name = "user_id"
    _follow_changes = False

    room_id = fields.Many2one("discuss.room", string="Room", required=True, ondelete="cascade")
    user_id = fields.Many2one("auth.user", string="User", required=True, ondelete="cascade",
                              index=True)  # fmt: skip
    role = fields.Selection(ROLES, required=True, default="member")
    last_read_id = fields.Integer("Last message read", help="Messages after it are unread.")
    notify = fields.Selection(NOTIFY, required=True, default="all",
                              help="What a banner is shown for.")  # fmt: skip
    muted = fields.Boolean(help="Quiet but for mentions, and not counted in the unread total.")
    pinned = fields.Boolean(help="Shown at the top of the user's rooms.")

    _once = models.UniqueIndex("room_id", "user_id", message="Already a member of this room.")

    @api.private
    def _room_ids(self, uid: int, room_ids: Sequence[int]) -> list[int]:
        """Those of ``room_ids`` that ``uid`` is a member of."""
        rows: list[dict[str, Any]] = self.search_read(
            [("user_id", "=", uid), ("room_id", "in", list(room_ids))], ["room_id"]
        )
        return sorted(row["room_id"] for row in rows)
