# SPDX-License-Identifier: Apache-2.0
"""Contacts and their meetings."""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa

from modora import ui, view
from modora.orm import fields, models


class ContactAgenda(models.Model):
    _inherit = "contact.contact"

    meeting_count = fields.Integer(string="Meetings", compute="_compute_meeting_count")

    def _compute_meeting_count(self) -> None:
        """The events a contact takes part in, whoever may read them (one query)."""
        table = self.env["agenda.attendee"]._sa_table
        # a contact being edited in a form is a copy in memory of the one with the meetings
        saved = {c: c.id if type(c.id) is int else getattr(c.id, "origin", None) for c in self}
        self.env.flush_all()
        rows = self.env.cr.execute(
            sa.select(table.c.contact_id, sa.func.count())
            .where(table.c.contact_id.in_({i for i in saved.values() if i}))
            .group_by(table.c.contact_id)
        ).all()
        counts = dict(tuple(row) for row in rows)
        for contact in self:
            contact.meeting_count = counts.get(saved[contact], 0)

    @view(id="contact_form_agenda", inherit_id="contact.contact_form")
    def _view_form_agenda(self) -> Any:
        return ui.inherit(ui.inside(
            ui.stat_buttons(),
            ui.stat_button("agenda.action_contact_events", type="action", string="Meetings",
                           icon="calendar", count="meeting_count"),
        ))  # fmt: skip
