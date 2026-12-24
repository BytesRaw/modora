# SPDX-License-Identifier: Apache-2.0
# pyright: reportAttributeAccessIssue=false
"""Meeting activities: planning one puts an event in the agenda."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from typing import Any

from modora import ui, view
from modora.addons.agenda.calendar import to_local, to_utc, zone
from modora.orm import Command, api, fields, models

DAY = (time(9), time(18))
"""The hours meetings are planned in."""
LENGTH = timedelta(hours=1)


class MailActivityAgenda(models.Model):
    _inherit = "mail.activity"

    event_id = fields.Many2one("agenda.event", string="Event", ondelete="set null", index=True,
                               readonly=True, copy=False)  # fmt: skip

    def create(self, vals_list: Any) -> Any:
        rows = [vals_list] if isinstance(vals_list, dict) else vals_list
        if not self.env.su:  # through its activity, a user could move the event of another
            rows = [{k: v for k, v in row.items() if k != "event_id"} for row in rows]
        activities = super().create(rows)
        meetings = activities.sudo().filtered(
            lambda a: a.kind_id.category == "meeting" and not a.event_id
        )
        if meetings:
            meetings._plan_events()
        return activities

    @api.private
    def _plan_events(self) -> None:
        """An event of an hour for each activity, at the first free hour of its user that day
        (at 9:00 when there is none)."""
        users = self.mapped("user_id")
        users._contacts()
        env = self.env["agenda.event"]
        taken: dict[int, list[tuple[datetime, datetime]]] = {}
        values = []
        about: dict[str, set[int]] = {}
        for activity in self:
            about.setdefault(activity.res_model, set()).add(activity.res_id)
        invited = {model: env._guests(model, ids) for model, ids in about.items()}
        for activity in self:
            user = activity.user_id
            tz = zone(user.tz)
            day = activity.date_deadline
            contact = user.contact_id.id
            first, last = (to_utc(datetime.combine(day, hour), tz) for hour in DAY)
            busy = [*env._busy_times([contact], first, last).get(contact, []),
                    *taken.get(contact, [])]  # fmt: skip
            start = first
            while start + LENGTH <= last:
                if all(start >= b or start + LENGTH <= a for a, b in busy):
                    break
                start += timedelta(minutes=30)
            else:
                start = first
            taken.setdefault(contact, []).append((start, start + LENGTH))
            guests = invited[activity.res_model].get(activity.res_id, [])
            values.append({
                "name": activity.summary, "start": start, "stop": start + LENGTH,
                "tz": user.tz or "UTC", "user_id": user.id, "res_model": activity.res_model,
                "res_id": activity.res_id,
                "attendee_ids": [Command.create({"contact_id": g}) for g in guests if g != contact],
            })  # fmt: skip
        events = env.with_context(agenda_moved=True).create(values)
        for activity, event in zip(self, events, strict=True):
            activity.event_id = event

    def write(self, vals: Any) -> bool:
        """A new day moves the event too, at the same hour."""
        if not self.env.su:
            vals = {k: v for k, v in vals.items() if k != "event_id"}
        moved = "date_deadline" in vals and not self.env.context.get("agenda_moved")
        result = super().write(vals)
        if moved:
            for activity in self.sudo().filtered("event_id"):
                event = activity.event_id
                days = (activity.date_deadline - event._local_start().date()).days
                if days and event.state == "confirmed":
                    tz = event._zone()
                    by = timedelta(days=days)
                    event.write({"start": _later(event.start, by, tz),
                                 "stop": _later(event.stop, by, tz)})  # fmt: skip
        return result

    def action_done(self, feedback: str | None = None) -> bool:
        return super(MailActivityAgenda, self.with_context(agenda_done=True)).action_done(feedback)

    def unlink(self) -> bool:
        """An activity given up takes its event with it, unless people were invited to it; one
        that is done leaves it."""
        events = self.env["agenda.event"].sudo()
        if not self.env.context.get("agenda_done"):
            events = self.sudo().mapped("event_id").filtered(
                lambda e: not e.series_id and all(a.sent_sequence < 0 for a in e.attendee_ids)
            )  # fmt: skip
        result = super().unlink()
        if events:
            events.unlink()
        return result

    @api.private
    def _addresses(self) -> dict[int, str]:
        """Meetings take place in the agenda."""
        events = {a.id: a.event_id.id for a in self if a.event_id}
        if not events:
            return super()._addresses()
        paths = self.env["sys.action"]._record_paths("agenda.event", list(events.values()))
        found = {id_: paths[event] for id_, event in events.items() if event in paths}
        return {**super()._addresses(), **found}

    @view(id="activity_form_agenda", inherit_id="mail.activity_form")
    def _view_form_agenda(self) -> Any:
        return ui.inherit(ui.after(ui.field("date_deadline"),
                                   ui.field("event_id", invisible="not event_id")))  # fmt: skip


def _later(moment: datetime, by: timedelta, tz: Any) -> datetime:
    """``moment`` moved by whole days at the same local hour."""
    return to_utc(to_local(moment, tz) + by, tz)
