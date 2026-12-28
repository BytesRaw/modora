# SPDX-License-Identifier: Apache-2.0
"""Kinds of activities (email, call, meeting, to-do): an icon, a default summary and delay,
and the kind to suggest next once an activity of this kind is done."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from modora import ui, view
from modora.orm import api, fields, models
from modora.tools.timezones import to_local

CATEGORIES = [("email", "Email"), ("call", "Call"), ("meeting", "Meeting"), ("todo", "To do")]
DELAY_UNITS = [("days", "Days"), ("business_hours", "Business hours")]


def deadline_after(env: Any, count: int, unit: str | None, start: Any = None) -> date:
    """The due date ``count`` days, or business hours (in the company's working schedule),
    after ``start`` (default: now), in the user's time zone."""
    now = start or fields.Datetime.now()
    if unit == "business_hours" and count:
        schedule = env["org.schedule"].sudo()._default_schedule()
        if schedule:
            due = schedule._work_week().add_hours(now, count)
        else:
            due = now + timedelta(hours=count)
    else:
        due = now + timedelta(days=count or 0)
    return to_local(due, env.zone).date()


class MailActivityKind(models.Model):
    _name = "mail.activity.kind"
    _description = "Activity kind"
    _order = "sequence, id"

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    category = fields.Selection(CATEGORIES, default="todo", required=True)
    icon = fields.Char(help="Icon name shown with the activity (e.g. phone, mail, users).")
    summary = fields.Char(string="Default summary", translate=True)
    delay_count = fields.Integer(string="Due after", default=0)
    delay_unit = fields.Selection(DELAY_UNITS, string="Unit", default="days", required=True)
    next_kind_id = fields.Many2one("mail.activity.kind", string="Suggest next",
                                   ondelete="set null",
                                   help="Offered as the next activity once one is done.")  # fmt: skip

    @api.private
    def _deadline(self, start: Any = None) -> date:
        """The default due date of an activity of this kind planned at ``start`` (now)."""
        self.ensure_one()
        return deadline_after(self.env, self.delay_count, self.delay_unit, start)

    @view(id="activity_kind_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("sequence", widget="handle"), ui.field("name"), ui.field("category"),
            ui.field("delay_count"), ui.field("delay_unit"), ui.field("next_kind_id"),
        )  # fmt: skip

    @view(id="activity_kind_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(ui.group(
            ui.group(ui.field("name"), ui.field("category"), ui.field("icon"),
                     ui.field("summary"), name="main"),
            ui.group(ui.field("delay_count"), ui.field("delay_unit"), ui.field("next_kind_id"),
                     name="planning"),
        )))  # fmt: skip
