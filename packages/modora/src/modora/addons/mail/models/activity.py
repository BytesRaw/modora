# SPDX-License-Identifier: Apache-2.0
"""Activities: things to do about a record, by a date, for a user."""

from __future__ import annotations

from datetime import date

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
