# SPDX-License-Identifier: Apache-2.0
"""Who takes part in an event, and what they answered."""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa

from modora import _for
from modora.db.functions import in_ids
from modora.orm import api, events, fields, models

REPLIES = [
    ("needs_action", "No answer yet"),
    ("accepted", "Accepted"),
    ("tentative", "Maybe"),
    ("declined", "Declined"),
]


def _said(lang: str | None, reply: str, who: str, event: str) -> str:
    if reply == "accepted":
        return _for(lang, "{who} accepted {event}", who=who, event=event)
    if reply == "tentative":
        return _for(lang, "{who} may come to {event}", who=who, event=event)
    return _for(lang, "{who} declined {event}", who=who, event=event)


class AgendaAttendee(models.Model):
    _name = "agenda.attendee"
    _description = "Attendee"
    _custom_fields = True
    _order = "id"
    _rec_name = "contact_id"

    event_id = fields.Many2one("agenda.event", string="Event", required=True, ondelete="cascade",
                               index=True)  # fmt: skip
    contact_id = fields.Many2one("contact.contact", string="Attendee", required=True,
                                 ondelete="cascade", index=True)  # fmt: skip
    user_id = fields.Many2one("auth.user", string="User", ondelete="set null", index=True,
                              readonly=True, help="The user this contact is.")  # fmt: skip
    email = fields.Char(related="contact_id.email")
    is_organizer = fields.Boolean(string="Organizer", readonly=True)
    reply = fields.Selection(REPLIES, default="needs_action", required=True)
    replied_on = fields.Datetime(string="Answered on", readonly=True, copy=False)
    comment = fields.Char(readonly=True, copy=False, help="What they wrote with their answer.")
    sent_sequence = fields.Integer(default=-1, readonly=True, copy=False,
                                   help="The version of the event they were last told by email "
                                   "(-1: they were not invited yet).")  # fmt: skip

    _contact_unique = models.UniqueIndex(
        "event_id", "contact_id", message="This contact already takes part in the event."
    )

    @api.private
    def _merge_prepare(
        self, model_name: str, field_name: str, target_id: int, source_ids: list[int]
    ) -> None:
        """Contacts merged that take part in the same event: the organizer stays, else the one
        who answered, else the contact kept."""
        if field_name != "contact_id":
            return
        table = self._sa_table
        rows = self.env.cr.execute(
            sa.select(table.c.id, table.c.event_id, table.c.contact_id, table.c.is_organizer,
                      table.c.reply)
            .where(in_ids(table.c.contact_id, [target_id, *source_ids]))
        ).all()  # fmt: skip
        rows = sorted(rows, key=lambda r: (not r.is_organizer, r.reply == "needs_action",
                                           r.contact_id != target_id, r.id))  # fmt: skip
        kept: set[int] = set()
        double = []
        for row in rows:
            if row.event_id in kept:
                double.append(row.id)
            kept.add(row.event_id)
        if double:
            self.env.cr.execute(sa.delete(table).where(in_ids(table.c.id, double)))

    def create(self, vals_list: Any) -> Any:
        rows = [vals_list] if isinstance(vals_list, dict) else list(vals_list)
        contacts = {row["contact_id"] for row in rows if row.get("contact_id")}
        users = self.env["auth.user"].sudo().search([("contact_id", "in", sorted(contacts))])
        by_contact = {user.contact_id.id: user.id for user in users}
        attendees = super().create(
            [{**row, "user_id": by_contact.get(row.get("contact_id"), False)} for row in rows]
        )
        attendees.sudo()._tell_users()
        return attendees

    def write(self, vals: Any) -> bool:
        """Another contact is another attendee: not asked yet."""
        if vals.get("contact_id"):
            user = self.env["auth.user"].sudo().search(
                [("contact_id", "=", vals["contact_id"])], limit=1
            )  # fmt: skip
            vals = {"reply": "needs_action", "replied_on": False, "comment": False,
                    **vals, "user_id": user.id or False, "sent_sequence": -1}  # fmt: skip
        return super().write(vals)

    @api.private
    def _tell_users(self) -> None:
        """An inbox item for each user who was added to an event by someone else; for a series
        only about its first event."""
        items, series = [], set()
        for attendee in self.filtered(lambda a: a.user_id and not a.is_organizer):
            event = attendee.event_id
            if event.series_id:
                key = (event.series_id.id, attendee.user_id.id)
                if key in series or event.origin != event.series_id.start:
                    continue
                series.add(key)
            items.append({
                "user_id": attendee.user_id.id, "kind": "assignment", "author_id": self.env.uid,
                "res_model": event._name, "res_id": event.id, "record_name": event.name,
                "summary": _for(attendee.user_id.lang, "{who} invited you: {event}",
                                who=event.user_id.name, event=event.name),
            })  # fmt: skip
        if items:
            self.env["mail.inbox"].sudo()._notify(items)

    @api.private
    def _answer(self, reply: str, comment: str | None = None) -> None:
        """Take an answer, and tell the organizers."""
        self.write({"reply": reply, "replied_on": fields.Datetime.now(), "comment": comment or False})  # fmt: skip
        events.record_change(self.mapped("event_id"))  # open pages show the answer
        told: set[Any] = set()
        items = []
        for attendee in self:
            event = attendee.event_id
            key = (event.series_id.id or f"event {event.id}", attendee.contact_id.id)
            if key in told or attendee.is_organizer:
                continue
            told.add(key)
            items.append({
                "user_id": event.user_id.id, "kind": "message",
                "author_id": attendee.user_id.id or False,
                "res_model": event._name, "res_id": event.id, "record_name": event.name,
                "summary": _said(event.user_id.lang, reply, attendee.contact_id.name, event.name),
                "body": comment or False,
            })  # fmt: skip
        if items:
            self.env["mail.inbox"].sudo()._notify(items)

    def unlink(self) -> bool:
        """Those who were invited by email are told that they no longer are."""
        told = self.sudo().filtered(
            lambda a: a.sent_sequence >= 0 and a.event_id.state == "confirmed"
        )
        for event in told.mapped("event_id"):
            leaving = told.filtered(lambda a, event=event: a.event_id == event)
            event._send_calendar("CANCEL", leaving, whole=False)
        return super().unlink()
