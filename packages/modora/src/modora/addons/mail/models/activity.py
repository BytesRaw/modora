# SPDX-License-Identifier: Apache-2.0
"""Activities: things to do about a record, by a date, for a user."""

from __future__ import annotations

from datetime import date
from typing import Any

from modora import ui, view
from modora.exceptions import AccessError
from modora.orm import api, fields, models
from modora.tools.html import text_to_html

ACTIVITY_STATES = [("overdue", "Overdue"), ("today", "Today"), ("planned", "Planned")]


def _default_user(model: models.BaseModel) -> int:
    return model.env.uid


class MailActivity(models.Model):
    _name = "mail.activity"
    _description = "Activity"
    _order = "date_deadline, id"
    _rec_name = "summary"

    res_model = fields.Char(string="Model", required=True, index=True)
    res_id = fields.Integer(string="Record", required=True, index=True)
    summary = fields.Char(required=True)
    note = fields.Text()
    date_deadline = fields.Date(string="Due date", required=True, default=fields.Date.today)
    user_id = fields.Many2one("auth.user", string="Assigned to", default=_default_user,
                              required=True, ondelete="cascade", index=True)  # fmt: skip
    state = fields.Selection(ACTIVITY_STATES, compute="_compute_state")

    @api.depends("date_deadline")
    def _compute_state(self) -> None:
        today = date.today()
        for activity in self:
            deadline = activity.date_deadline
            if not deadline or deadline > today:
                activity.state = "planned"
            else:
                activity.state = "today" if deadline == today else "overdue"

    @api.private
    def _records(self) -> list[models.BaseModel]:
        return [
            self.env[a.res_model].browse(a.res_id) for a in self.sudo() if a.res_model in self.env
        ]

    def action_done(self, feedback: str | None = None) -> bool:
        """Mark the activities done: a note is logged on each record and the activity goes."""
        for activity in self.sudo():
            record = self.env[activity.res_model].browse(activity.res_id)
            if not record.exists():
                continue
            if not self.env.su and activity.user_id.id != self.env.uid:
                record.check_access("read")  # anyone who can see the record may close it
            text = f"Done: {activity.summary}" + (f"\n\n{feedback}" if feedback else "")
            record._message_post(body_html=text_to_html(text), message_type="notification")
        records = self._records()
        self.sudo().unlink()
        for record in records:
            record._notify_thread("mail.activity/changed", {})
        return True

    def unlink(self) -> bool:
        if not self.env.su:
            for activity in self.sudo():
                if activity.user_id.id != self.env.uid and activity.create_uid.id != self.env.uid:
                    raise AccessError("Only the assignee or the author may delete an activity.")
        return super().unlink()

    @view(id="activity_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("date_deadline"), ui.field("summary"), ui.field("res_model"),
            ui.field("user_id"), ui.field("state", widget="badge"), create=False,
        )  # fmt: skip

    @view(id="activity_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("action_done", string="Mark done")),
            ui.sheet(ui.group(
                ui.group(ui.field("summary"), ui.field("user_id"), ui.field("date_deadline"),
                         name="main"),
                ui.group(ui.field("res_model"), ui.field("res_id"), ui.field("state"),
                         name="record"),
            ), ui.group(ui.field("note"), name="note")),
            create=False,
        )  # fmt: skip

    @view(id="activity_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("summary"), ui.field("user_id"),
            ui.filter("mine", "My activities", domain="[('user_id', '=', uid)]"),
            ui.group_by("user_id"),
        )  # fmt: skip
