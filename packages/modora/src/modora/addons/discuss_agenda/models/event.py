# SPDX-License-Identifier: Apache-2.0
# pyright: reportAttributeAccessIssue=false
"""Events held as a call in the direct chat of the users who take part."""

from __future__ import annotations

from typing import Any

from modora import _, ui, view
from modora.addons.discuss.models.room import MAX_PEOPLE
from modora.exceptions import UserError
from modora.orm import api, fields, models


class AgendaEventCall(models.Model):
    _inherit = "agenda.event"

    in_discuss = fields.Boolean(string="Call in Modora", help="The attendees who are users meet "
                                "in a call; it takes place in their direct chat.")  # fmt: skip
    can_join = fields.Boolean(compute="_compute_can_join")

    @api.depends("in_discuss", "state", "attendee_ids.reply", "attendee_ids.user_id")
    def _compute_can_join(self) -> None:
        uid = self.env.uid
        for event in self:
            users = event.sudo()._users() if event.in_discuss else event.env["auth.user"]
            event.can_join = event.state == "confirmed" and uid in users.ids and len(users) > 1

    @api.private
    def _shared_values(self) -> dict[str, Any]:
        return {**super()._shared_values(), "in_discuss": self.in_discuss}

    @api.private
    def _call_room(self) -> int | None:
        """The direct chat of the users who take part, seen from the first of them; ``None``
        when there are too few or too many for one."""
        event = self.sudo()
        rooms = event.env["discuss.room"]
        users = rooms._people(event._users().ids).ids
        if not 1 < len(users) <= MAX_PEOPLE:
            return None
        return rooms.with_user(users[0]).open_direct(users)

    def action_join_call(self) -> dict[str, Any]:
        """Open the call of this meeting; nobody is rung, the others join when they come."""
        self.ensure_one()
        self.check_access("read")
        if not self.in_discuss or self.state != "confirmed":
            raise UserError(_("This event has no call."))
        if self.env.uid not in self.sudo()._users().ids:
            raise UserError(_("Only those who take part can join the call."))
        room = self._call_room()
        if not room:
            raise UserError(
                _("A call needs 2 to {MAX_PEOPLE} attendees who use Modora.", MAX_PEOPLE=MAX_PEOPLE)
            )
        return {"type": "url", "url": f"/web/discuss/{room}?call=meet", "target": "self"}

    @api.private
    def _reminder_paths(self) -> dict[int, str]:
        paths = super()._reminder_paths()
        for event in self.filtered("in_discuss"):
            room = event._call_room()
            if room:
                paths[event.id] = f"/web/discuss/{room}?call=meet"
        return paths

    @view(id="event_form_call", inherit_id="agenda.event_form")
    def _view_form_call(self) -> Any:
        return ui.inherit(
            ui.xpath("//header/button[1]", "before")(
                ui.button("action_join_call", string="Join the call", icon="video",
                          class_="primary", invisible="not can_join or not id"),
            ),
            ui.after(ui.field("url"), ui.field("in_discuss"),
                     ui.field("can_join", invisible="1")),
        )  # fmt: skip
