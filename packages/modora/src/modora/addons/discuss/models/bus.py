# SPDX-License-Identifier: Apache-2.0
# pyright: reportAttributeAccessIssue=false
"""Bus channels of rooms: only members may follow one."""

from __future__ import annotations

from collections.abc import Sequence

from modora.orm import api, models

PREFIX = "discuss.room:"


def room_channel(room_id: int) -> str:
    """The bus channel of a room."""
    return f"{PREFIX}{room_id}"


class SysBusRooms(models.Model):
    _inherit = "sys.bus"

    @api.private
    def _check_channels(self, channels: Sequence[str]) -> list[str]:
        """Rooms the user is a member of are allowed too (one query for all of them)."""
        rooms = {
            int(channel[len(PREFIX) :]): channel
            for channel in channels
            if channel.startswith(PREFIX) and channel[len(PREFIX) :].isdigit()
        }
        allowed = super()._check_channels([c for c in channels if not c.startswith(PREFIX)])
        if rooms:
            mine = self.env["discuss.member"].sudo()._room_ids(self.env.uid, sorted(rooms))
            allowed += [rooms[room_id] for room_id in mine]
        return allowed
