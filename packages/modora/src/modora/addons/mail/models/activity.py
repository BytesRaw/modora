# SPDX-License-Identifier: Apache-2.0
"""Activities: things to do about a record, by a date, for a user."""

from __future__ import annotations

from datetime import date, timedelta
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
    kind_id = fields.Many2one("mail.activity.kind", string="Kind", ondelete="set null")
    category = fields.Selection(related="kind_id.category")
    cadence_id = fields.Many2one("mail.cadence", string="Cadence", ondelete="cascade",
                                 index=True)  # fmt: skip
    cadence_step_id = fields.Many2one("mail.cadence.step", string="Cadence step",
                                      ondelete="cascade")  # fmt: skip
    cadence_starter_id = fields.Many2one("auth.user", string="Cadence started by",
                                         ondelete="set null")  # fmt: skip
    due_notified = fields.Boolean(string="Due notice sent", default=False, copy=False)

    def create(self, vals_list: Any) -> Any:
        activities = super().create(vals_list)
        author = self.env.user
        activities.sudo()._notify_assignees(author)
        return activities

    def write(self, vals: Any) -> bool:
        reassigned = "user_id" in vals and vals["user_id"] != self.env.uid
        result = super().write(vals)
        if reassigned:
            self.sudo()._notify_assignees(self.env.user)
        return result

    @api.private
    def _notify_assignees(self, author: Any) -> None:
        """Inbox items for the users of these activities that someone else planned."""
        items = [
            {"user_id": a.user_id.id, "kind": "assignment", "author_id": author.id,
             "activity_id": a.id, "res_model": a.res_model, "res_id": a.res_id,
             "summary": f"{author.name}: {a.summary}", "record_name": False}
            for a in self if a.user_id and a.user_id != author
        ]  # fmt: skip
        if items:
            self.env["mail.inbox"].sudo()._notify(items)

    @api.private
    def _cron_due(self) -> int:
        """Inbox items for the activities due today or overdue (once per activity)."""
        due = self.sudo().search(
            [("date_deadline", "<=", fields.Date.today()), ("due_notified", "=", False)]
        )
        if not due:
            return 0
        self.env["mail.inbox"].sudo()._notify(
            {"user_id": a.user_id.id, "kind": "activity", "activity_id": a.id,
             "res_model": a.res_model, "res_id": a.res_id, "summary": f"Due: {a.summary}"}
            for a in due
        )  # fmt: skip
        due.write({"due_notified": True})
        return len(due)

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

    @api.model
    @api.readonly
    def load_mine(self, limit: int = 30) -> list[dict[str, Any]]:
        """The current user's activities, soonest first (the Activities tab of the bell), each
        with its record's name and web client address. Names come only from records the user
        may read (one search per model)."""
        activities = self.search([("user_id", "=", self.env.uid)], order="date_deadline, id",
                                 limit=limit)  # fmt: skip
        by_model: dict[str, set[int]] = {}
        for activity in activities:
            by_model.setdefault(activity.res_model, set()).add(activity.res_id)
        names: dict[tuple[str, int], str] = {}
        paths: dict[tuple[str, int], str] = {}
        actions = self.env["sys.action"]
        for model, ids in by_model.items():
            if model not in self.env:
                continue
            readable = self.env[model].search([("id", "in", sorted(ids))])
            for record in readable:
                names[(model, record.id)] = record.display_name or ""
            for res_id, path in actions._record_paths(model, readable.ids).items():
                paths[(model, res_id)] = path
        labels = {model: self.env[model]._description or model for model in by_model
                  if model in self.env}  # fmt: skip
        today = date.today()
        rows = []
        for a in activities:
            key = (a.res_model, a.res_id)
            deadline = a.date_deadline
            state = "planned" if not deadline or deadline > today else (
                "today" if deadline == today else "overdue")  # fmt: skip
            rows.append({
                "id": a.id,
                "summary": a.summary,
                "date_deadline": deadline.isoformat() if deadline else None,
                "state": state,
                "kind": a.kind_id.name or None,
                "icon": a.kind_id.icon or None,
                "res_model": a.res_model,
                "model_label": labels.get(a.res_model, a.res_model),
                "res_id": a.res_id,
                "record_name": names.get(key, ""),
                "url": paths.get(key),
            })  # fmt: skip
        return rows

    def action_tomorrow(self) -> bool:
        """Move the activities to tomorrow."""
        self.write({"date_deadline": date.today() + timedelta(days=1)})
        return True

    def action_done(self, feedback: str | None = None) -> bool:
        """Mark the activities done: a note is logged on each record, the activity goes, and a
        cadence moves on to its next step. Works in batch (a few queries per model)."""
        from modora.addons.mail.models.cadence import advance

        activities = self.sudo().exists()
        if not activities:
            return True
        by_model: dict[str, list[Any]] = {}
        for activity in activities:
            by_model.setdefault(activity.res_model, []).append(activity)
        done: list[int] = []
        for model, items in by_model.items():
            if model not in self.env:
                continue
            records = self.env[model].browse(list(dict.fromkeys(a.res_id for a in items)))
            alive = set(records.sudo().exists().ids)
            if not self.env.su:  # anyone who can see the record may close its activities
                others = [a.res_id for a in items if a.user_id.id != self.env.uid]
                if others:
                    self.env[model].browse([i for i in others if i in alive]).check_access("read")
            bodies: dict[int, str] = {}
            for activity in items:
                if activity.res_id not in alive:
                    continue
                text = f"Done: {activity.summary}" + (f"\n\n{feedback}" if feedback else "")
                bodies.setdefault(activity.res_id, "")
                bodies[activity.res_id] += text_to_html(text)
                done.append(activity.id)
            if bodies:
                self.env[model].browse(list(bodies))._message_log_many(bodies)
        advance(self.env(su=True), activities.browse(done))
        touched = {model: sorted({a.res_id for a in items}) for model, items in by_model.items()}
        activities.unlink()
        for model, ids in touched.items():
            if model in self.env:
                self.env[model].browse(ids)._notify_thread("mail.activity/changed", {})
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
