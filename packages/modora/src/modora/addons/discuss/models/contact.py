# SPDX-License-Identifier: Apache-2.0
# pyright: reportAttributeAccessIssue=false
"""Contacts who use Modora can be called."""

from __future__ import annotations

from typing import Any

from modora import _, ui, view
from modora.exceptions import UserError
from modora.orm import api, fields, models


class ContactDiscuss(models.Model):
    _inherit = "contact.contact"

    can_call = fields.Boolean(string="Can be called", compute="_compute_can_call",
                              help="Another user of this database.")  # fmt: skip

    @api.private
    def _callable_users(self) -> dict[int, int]:
        """``{contact id: user id}`` of the contacts who are other active internal users (one
        query for the users, one for their groups)."""
        ids = [c.id if type(c.id) is int else getattr(c.id, "origin", None) for c in self]
        users = self.env["auth.user"].sudo().search(
            [("contact_id", "in", [i for i in ids if i]), ("id", "!=", self.env.uid)]
        )  # fmt: skip
        if not users:
            return {}
        people = self.env["discuss.room"]._people(users.ids)
        return {user.contact_id.id: user.id for user in people}

    def _compute_can_call(self) -> None:
        users = self._callable_users()
        for contact in self:
            id_ = contact.id if type(contact.id) is int else getattr(contact.id, "origin", None)
            contact.can_call = id_ in users

    def action_call(self) -> dict[str, Any]:
        """Open the direct chat with this contact, ready to call them."""
        self.ensure_one()
        self.check_access("read")
        user = self._callable_users().get(self.id)
        if not user:
            raise UserError(
                _("{value} does not use Modora: only users can be called.", value=self.name)
            )
        room = self.env["discuss.room"].open_direct([user])
        return {"type": "url", "url": f"/web/discuss/{room}?call=1", "target": "self"}

    @view(id="contact_form_discuss", inherit_id="contact.contact_form")
    def _view_form_discuss(self) -> Any:
        return ui.inherit(ui.xpath("//header/button[1]", "before")(
            ui.button("action_call", string="Call", icon="phone", invisible="not can_call"),
        ))  # fmt: skip
