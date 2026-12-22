# SPDX-License-Identifier: Apache-2.0
"""Repeated events: each time is an event of its own, made from the rule up to a year ahead."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

from modora.addons.agenda.calendar import to_local, to_utc, zone
from modora.orm import Command, api, fields, models
from modora.tools.rrule import Rule

HORIZON = timedelta(days=370)
"""How far ahead of today events are made."""
MAX_EVENTS = 750
"""Events made at once for one series; the daily job goes on where it stopped."""


class AgendaSeries(models.Model):
    _name = "agenda.series"
    _description = "Repeated event"
    _order = "id"
    _rec_name = "rule"

    rule = fields.Char(required=True, help="The recurrence rule (RFC 5545).")
    start = fields.Datetime(string="First start", required=True,
                            help="In the time of the series' own time zone.")  # fmt: skip
    minutes = fields.Integer(string="Length", required=True, help="In minutes.")
    all_day = fields.Boolean()
    tz = fields.Char(string="Time zone", required=True, default="UTC")
    uid = fields.Char(string="UID", required=True, copy=False,
                      default=lambda model: f"{uuid.uuid4()}@modora")  # fmt: skip
    skipped = fields.Json(help="The times left out, as events that were deleted.")
    made_until = fields.Datetime(help="Up to when events were made (local time).")
    ended = fields.Boolean(help="No more events will come.")
    event_ids = fields.One2many("agenda.event", "series_id", string="Events")

    @api.private
    def _make_events(self, source: Any) -> Any:
        """Create the events still missing up to the horizon, as copies of ``source`` (the
        latest event of the series), in one batch."""
        self.ensure_one()
        tz = zone("UTC" if self.all_day else self.tz)
        limit = max(to_local(fields.Datetime.now(), tz), self.start) + HORIZON
        length = timedelta(minutes=self.minutes)
        skipped = set(self.skipped or [])
        values: list[dict[str, Any]] = []
        last, ended = self.made_until, True
        shared = source._shared_values()
        people = source._attendee_values()
        for start in Rule.parse(self.rule).starts(self.start, tz):
            if last and start <= last:
                continue
            if start > limit or len(values) >= MAX_EVENTS:
                ended = False
                break
            last = start
            if start.isoformat() not in skipped:
                values.append({
                    **shared, "series_id": self.id, "origin": start,
                    "start": to_utc(start, tz), "stop": to_utc(start + length, tz),
                    "attendee_ids": [Command.create(dict(person)) for person in people],
                })  # fmt: skip
        self.write({"made_until": last, "ended": ended})
        events = self.env["agenda.event"].with_context(agenda_plain=True)
        return events.create(values) if values else events.browse()

    @api.private
    def _cron_extend(self) -> int:
        """Make the next events of the series that go on; returns how many were made."""
        made = 0
        soon = fields.Datetime.now() + HORIZON - timedelta(days=1)
        for series in self.sudo().search([("ended", "=", False), ("made_until", "<", soon)]):
            last = series.event_ids.sorted("origin")[-1:]
            if last:
                made += len(series._make_events(last))
            else:
                series.ended = True  # all of its events were deleted
        return made

    @api.private
    def _end(self, before: datetime, tell: Any = None) -> None:
        """No event at ``before`` or later any more; the contacts who know the series are told
        (by default those who were invited to the events that stay)."""
        self.ensure_one()
        rule = Rule.parse(self.rule).ending(before - timedelta(seconds=1))
        self.write({"rule": str(rule), "ended": True})
        last = self.event_ids.sorted("origin")[-1:]
        if last:  # the forms of its events say so too
            says = ({"repeat_rule": str(rule)} if last.repeat == "custom"
                    else {"repeat_end": "until", "repeat_until": last.origin.date()})  # fmt: skip
            self.event_ids.with_context(agenda_plain=True).write(says)
        contacts = last.attendee_ids.filtered(lambda a: a.sent_sequence >= 0).mapped("contact_id")
        contacts = contacts & tell if tell is not None else contacts
        if last and contacts:
            events = self.event_ids.with_context(agenda_plain=True)
            events.write({"sequence": max(events.mapped("sequence")) + 1})
            last._send_calendar(
                "REQUEST",
                last.attendee_ids.filtered(lambda a: a.contact_id in contacts),
                whole=True,
            )

    @api.private
    def _skip(self, moments: list[datetime]) -> None:
        self.ensure_one()
        self.skipped = sorted({*(self.skipped or []), *(m.isoformat() for m in moments)})
