# SPDX-License-Identifier: Apache-2.0
# pyright: reportAttributeAccessIssue=false
"""Events: what happens when, about which record, with whom."""

from __future__ import annotations

import email.utils
import itertools
import logging
import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import date, datetime, timedelta
from typing import Any

import sqlalchemy as sa

from modora import _, _for, ui, view
from modora.addons.agenda.calendar import one_event, replies, series
from modora.addons.agenda.models.attendee import REPLIES
from modora.exceptions import UserError, ValidationError
from modora.orm import Command, api, fields, models
from modora.tools.formatting import format_datetime
from modora.tools.html import text_to_html
from modora.tools.rrule import WEEKDAYS, Rule
from modora.tools.timezones import to_local, to_utc, zone

_logger = logging.getLogger(__name__)

REPEATS = [
    ("none", "Does not repeat"),
    ("daily", "Daily"),
    ("weekly", "Weekly"),
    ("monthly", "Monthly, on the same date"),
    ("monthly_weekday", "Monthly, on the same weekday"),
    ("yearly", "Yearly"),
    ("custom", "Own rule"),
]
REMIND = [
    ("none", "No reminder"),
    ("0", "When it begins"),
    ("5", "5 minutes before"),
    ("10", "10 minutes before"),
    ("30", "30 minutes before"),
    ("60", "1 hour before"),
    ("1440", "1 day before"),
]
LATE = timedelta(minutes=10)
"""Nobody is reminded of an event that began longer ago (the server was off)."""
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
TIMING = {"start", "stop", "all_day", "tz"}
REPEATING = {"repeat", "repeat_every", "repeat_end", "repeat_count", "repeat_until",
             "repeat_rule", *DAYS}  # fmt: skip
TOLD = {"name", "place", "url", "note", *TIMING}
"""Fields those invited were told: changing one needs an update."""
SHARED = ("name", "place", "url", "note", "user_id", "show_as", "private", "res_model", "res_id",
          "tz", "all_day", "remind", "sequence", "time_sequence", *sorted(REPEATING))  # fmt: skip
"""Fields each event of a series gets from the one before it."""
REMINDED_BY = {"start", "all_day", "state", "remind"}
KEPT = {"uid", "sequence", "time_sequence", "series_id", "origin"}
"""What only this module sets: through a series, a change reaches its other events."""


def _default_start(model: models.BaseModel) -> datetime:
    """The next half hour."""
    now = fields.Datetime.now().replace(second=0)
    return now + timedelta(minutes=30 - now.minute % 30)


def _default_stop(model: models.BaseModel) -> datetime:
    start = model.env.context.get("default_start")
    begins = fields.Datetime.to_datetime(start) if start else None
    return (begins or _default_start(model)) + timedelta(hours=1)


class AgendaEvent(models.Model):
    _name = "agenda.event"
    _inherit = "mail.thread"
    _description = "Event"
    _custom_fields = True
    _order = "start, id"
    _search_fields = ("name", "place")

    name = fields.Char(string="Title", required=True, tracking=True)
    start = fields.Datetime(required=True, index=True, default=_default_start, tracking=True)
    stop = fields.Datetime(string="End", required=True, default=_default_stop, tracking=True)
    all_day = fields.Boolean()
    tz = fields.Char(string="Time zone", required=True,
                     default=lambda model: model.env.user.tz or "UTC",
                     help="Repeated events keep their hour in this time zone.")  # fmt: skip
    until = fields.Datetime(compute="_compute_until", store=True, index=True,
                            help="The end, after the last day of an event of whole days.")  # fmt: skip
    place = fields.Char(tracking=True)
    url = fields.Char(string="Online meeting", help="The address of the call.")
    note = fields.Html(string="Description")
    state = fields.Selection([("confirmed", "Confirmed"), ("cancelled", "Cancelled")],
                             default="confirmed", required=True, readonly=True, copy=False,
                             tracking=True)  # fmt: skip
    user_id = fields.Many2one("auth.user", string="Organizer", required=True, index=True,
                              default=lambda model: model.env.uid)  # fmt: skip
    show_as = fields.Selection([("busy", "Busy"), ("free", "Free")], default="busy", required=True)
    private = fields.Boolean(help="Only the organizer and the attendees see it; others only see "
                             "that they are busy.")  # fmt: skip
    remind = fields.Selection(REMIND, string="Reminder", default="10", required=True,
                              help="Told to the organizer and the attendees who are users, but "
                              "not to who declined.")  # fmt: skip
    reminded_for = fields.Datetime(readonly=True, copy=False,
                                   help="The start people were reminded of: a new time is "
                                   "another reminder.")  # fmt: skip
    remind_at = fields.Datetime(compute="_compute_remind_at", store=True, index=True,
                                help="When to remind people, while they were not.")  # fmt: skip
    attendee_ids = fields.One2many("agenda.attendee", "event_id", string="Attendees")
    accepted_count = fields.Integer(string="Accepted", compute="_compute_accepted", store=True)
    my_reply = fields.Selection(REPLIES, string="My answer", compute="_compute_my_reply")
    to_send = fields.Boolean(compute="_compute_to_send",
                             help="Attendees who were not told by email yet.")  # fmt: skip
    busy_note = fields.Char(string="Not free", compute="_compute_busy_note",
                            help="Attendees who have something else at that time.")  # fmt: skip

    res_model = fields.Char(string="Model of the record", index=True)
    res_id = fields.Integer(string="Record ID")
    record_name = fields.Char(string="About", compute="_compute_record_name")

    uid = fields.Char(string="UID", required=True, readonly=True, copy=False,
                      default=lambda model: f"{uuid.uuid4()}@modora")  # fmt: skip
    sequence = fields.Integer(string="Version", readonly=True, copy=False, default=0)
    time_sequence = fields.Integer(readonly=True, copy=False, default=0,
                                   help="The version that last changed the time: earlier answers "
                                   "do not count.")  # fmt: skip

    series_id = fields.Many2one("agenda.series", string="Series", readonly=True, copy=False,
                                ondelete="set null", index=True)  # fmt: skip
    origin = fields.Datetime(readonly=True, copy=False,
                             help="The time the rule of the series gave it (local time).")  # fmt: skip
    repeat = fields.Selection(REPEATS, string="Repeat", default="none", required=True)
    repeat_every = fields.Integer(string="Every", default=1, required=True,
                                  help="2: every other day, week, month or year.")  # fmt: skip
    mon = fields.Boolean(string="Monday")
    tue = fields.Boolean(string="Tuesday")
    wed = fields.Boolean(string="Wednesday")
    thu = fields.Boolean(string="Thursday")
    fri = fields.Boolean(string="Friday")
    sat = fields.Boolean(string="Saturday")
    sun = fields.Boolean(string="Sunday")
    repeat_end = fields.Selection([("never", "Never"), ("count", "After a number of times"),
                                   ("until", "On a date")], string="Ends", default="never",
                                  required=True)  # fmt: skip
    repeat_count = fields.Integer(string="Times", default=10)
    repeat_until = fields.Date(string="Last day")
    repeat_rule = fields.Char(string="Rule", help="RFC 5545, e.g. FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,"
                              "FR;BYSETPOS=-1 for the last working day.")  # fmt: skip
    apply_to = fields.Selection([("one", "This event"), ("following", "This and the next ones"),
                                 ("all", "All events")], string="Changes apply to",
                                compute="_compute_apply_to", inverse="_inverse_apply_to")  # fmt: skip

    _record_idx = models.Index("res_model", "res_id")

    # ------------------------------------------------------------ values
    @api.constrains("start", "stop")
    def _check_times(self) -> None:
        for event in self:
            if event.stop < event.start:
                raise ValidationError(_("{event} ends before it begins.", event=event.name))

    @api.constrains("url")
    def _check_url(self) -> None:
        for event in self:
            if event.url and not event.url.lower().startswith(("https://", "http://")):
                raise ValidationError(_("The address of an online meeting begins with https://."))

    @api.onchange("start", "all_day")
    def _onchange_start(self) -> None:
        if self.start and (not self.stop or self.stop < self.start):
            self.stop = self.start if self.all_day else self.start + timedelta(hours=1)

    @api.onchange("repeat")
    def _onchange_repeat(self) -> None:
        if self.repeat == "weekly" and self.start and not any(self[day] for day in DAYS):
            self[DAYS[self._local_start().weekday()]] = True

    @api.depends("stop", "all_day")
    def _compute_until(self) -> None:
        for event in self:
            event.until = event.stop + timedelta(days=1) if event.all_day and event.stop else event.stop  # fmt: skip

    @api.depends("start", "all_day", "state", "remind", "reminded_for")
    def _compute_remind_at(self) -> None:
        """Whole days and what is over have no reminder."""
        now = fields.Datetime.now()
        for event in self:
            wanted = (event.state == "confirmed" and not event.all_day and event.start
                      and event.remind not in (False, None, "none")
                      and event.start > now and event.reminded_for != event.start)  # fmt: skip
            event.remind_at = (
                event.start - timedelta(minutes=int(event.remind)) if wanted else False
            )

    @api.depends("attendee_ids.reply")
    def _compute_accepted(self) -> None:
        for event in self:
            event.accepted_count = len(event.attendee_ids.filtered(lambda a: a.reply == "accepted"))

    @api.depends("attendee_ids.reply", "attendee_ids.user_id")
    def _compute_my_reply(self) -> None:
        uid = self.env.uid
        for event in self:
            mine = event.attendee_ids.filtered(lambda a: a.user_id.id == uid and not a.is_organizer)
            event.my_reply = mine[:1].reply or False

    @api.depends("attendee_ids.contact_id", "attendee_ids.sent_sequence", "sequence", "state")
    def _compute_to_send(self) -> None:
        for event in self:
            event.to_send = event.state == "confirmed" and bool(event._untold())

    @api.depends("start", "until", "show_as", "state", "attendee_ids.contact_id")
    def _compute_busy_note(self) -> None:
        for event in self:
            event.busy_note = False
            contacts = event.attendee_ids.mapped("contact_id")
            if not (contacts and event.start and event.until and event.state == "confirmed"):
                continue
            own = event.id if isinstance(event.id, int) else getattr(event.id, "origin", None)
            busy = self._busy_times(contacts.ids, event.start, event.until, without=own)
            names = [c.name for c in contacts if c.id in busy]
            if names:
                event.busy_note = (_("{names} are busy then.", names=", ".join(names)) if len(names) > 1
                                   else _("{name} is busy then.", name=names[0]))  # fmt: skip

    @api.depends("res_model", "res_id")
    def _compute_record_name(self) -> None:
        by_model: dict[str, set[int]] = defaultdict(set)
        for event in self:
            if event.res_model and event.res_id and event.res_model in self.env:
                by_model[event.res_model].add(event.res_id)
        names: dict[tuple[str, int], str] = {}
        for model, ids in by_model.items():
            if self.env[model]._access_info("read")[0]:
                found = self.env[model].with_context(active_test=False).search([("id", "in", sorted(ids))])  # fmt: skip
                names.update({(model, r.id): r.display_name or "" for r in found})
        for event in self:
            event.record_name = names.get((event.res_model or "", event.res_id or 0)) or False

    def _compute_apply_to(self) -> None:
        for event in self:
            event.apply_to = "one"

    def _inverse_apply_to(self) -> None:
        """Read by :meth:`write`."""

    def default_get(self, fields_list: Iterable[str]) -> dict[str, Any]:
        """An event about a record begins with the people it is about as attendees."""
        names = list(fields_list)
        values = super().default_get(names)
        context = self.env.context
        model, record_id = context.get("default_res_model"), context.get("default_res_id")
        if "attendee_ids" in names and "attendee_ids" not in values and record_id:
            guests = self._guests(model, [int(record_id)]).get(int(record_id), [])
            if guests:
                values["attendee_ids"] = [Command.create({"contact_id": id_}) for id_ in guests]
        return values

    @api.model
    @api.private
    def _guests(self, model: str | None, ids: Iterable[int]) -> dict[int, list[int]]:
        """``{record id: contact ids}``: whom records of ``model`` that the user may read are
        about (``_message_contacts`` of records with a thread)."""
        if not model or model not in self.env:
            return {}
        records = self.env[model]
        if not hasattr(type(records), "_message_contacts") or not records._access_info("read")[0]:
            return {}
        return records.search([("id", "in", list(ids))])._message_contacts()

    # ------------------------------------------------------------ writing
    @api.private
    def _zone(self) -> Any:
        """The zone the event's hours are kept in; whole days have none."""
        self.ensure_one()
        return zone("UTC" if self.all_day else self.tz)

    @api.private
    def _local_start(self) -> datetime:
        return to_local(self.start, self._zone())

    def create(self, vals_list: Any) -> Any:
        rows = [dict(row) for row in ([vals_list] if isinstance(vals_list, dict) else vals_list)]
        for row in rows:
            row.pop("apply_to", None)
            if not self.env.su:
                for name in KEPT:
                    row.pop(name, None)
        events = super().create(rows)
        events._expect_reminders()
        if self._plain():
            return events
        events._join_organizers()
        for event in events:
            if event.repeat != "none":
                event._repeat()
        return events

    @api.private
    def _plain(self) -> bool:
        """Whether this is a write of the module itself, without the consequences. Clients send a
        context too, so only the superuser's counts."""
        return self.env.su and bool(self.env.context.get("agenda_plain"))

    @api.private
    def _join_organizers(self) -> None:
        """The organizer of an event takes part in it."""
        su = self.sudo()
        self.mapped("user_id").sudo()._contacts()
        missing = []
        for event in su:
            contact = event.user_id.contact_id
            former = event.attendee_ids.filtered("is_organizer")
            if former and former.contact_id != contact:
                former.write({"is_organizer": False})
            mine = event.attendee_ids.filtered(lambda a, contact=contact: a.contact_id == contact)
            if mine:
                mine[:1].write({"is_organizer": True, "reply": "accepted"})
            else:
                missing.append({"event_id": event.id, "contact_id": contact.id,
                                "is_organizer": True, "reply": "accepted"})  # fmt: skip
        if missing:
            su.env["agenda.attendee"].create(missing)

    def write(self, vals: dict[str, Any]) -> bool:
        """Changes of a repeated event are of that one event, unless ``apply_to`` is
        ``following`` or ``all``. A new time or rule for several events makes them again from
        the first one on: what was changed on single events there is lost."""
        if self._plain():
            result = super().write(vals)
            if not REMINDED_BY.isdisjoint(vals):
                self._expect_reminders()
            return result
        vals = dict(vals) if self.env.su else {k: v for k, v in vals.items() if k not in KEPT}
        scope = vals.pop("apply_to", None) or "one"
        if scope not in ("one", "following", "all"):
            raise ValueError(f"apply_to is one, following or all, not {scope!r}")
        if not vals:
            return True
        timing = not TIMING.isdisjoint(vals)
        for event in self:
            new_rule = any(
                str(event[name] or "") != str(vals[name] or "") for name in REPEATING & vals.keys()
            )
            if new_rule or (timing and scope != "one" and event.series_id):
                event._write_again(vals, scope)
            else:
                event._write_events(vals, scope)
        return True

    @api.private
    def _write_events(self, vals: dict[str, Any], scope: str) -> None:
        """Write on this event or on those of its series the change applies to."""
        self.ensure_one()
        events = self
        if self.series_id and scope != "one":
            events = self.series_id.event_ids
            if scope == "following":
                events = events.filtered(lambda e: e.origin >= self.origin)
        times = {event.id: (event.start, event.stop, event.all_day) for event in events}
        people = vals.get("attendee_ids")
        others = events - self
        plain = {name: value for name, value in vals.items() if name != "attendee_ids"}
        if others and plain:
            super(AgendaEvent, others).write(plain)
        super().write(vals)
        if not REMINDED_BY.isdisjoint(vals):
            events._expect_reminders()
        if others and people:
            others._same_people(self)
        if "user_id" in vals:
            events._join_organizers()
        moved = events.filtered(lambda e: times[e.id] != (e.start, e.stop, e.all_day))
        if not TOLD.isdisjoint(vals):
            events._changed(moved)
        if moved:
            moved._move_activities()

    @api.private
    def _same_people(self, source: Any) -> None:
        """Give these events the attendees of ``source``."""
        wanted = source.attendee_ids.mapped("contact_id")
        attendees = self.mapped("attendee_ids")
        attendees.filtered(lambda a: a.contact_id not in wanted and not a.is_organizer).unlink()
        missing = [
            {"event_id": event.id, "contact_id": contact.id}
            for event in self
            for contact in wanted - event.attendee_ids.mapped("contact_id")
        ]
        if missing:
            self.env["agenda.attendee"].create(missing)

    @api.private
    def _changed(self, moved: Any) -> None:
        """Those who were invited have to be told; after a new time they have to answer again."""
        plain = self.sudo().with_context(agenda_plain=True)
        told = plain.filtered(lambda e: any(a.sent_sequence >= 0 for a in e.attendee_ids))
        by_sequence: dict[tuple[int, bool], list[int]] = defaultdict(list)
        for event in told:
            by_sequence[(event.sequence, event.id in moved.ids)].append(event.id)
        for (sequence, new_time), ids in by_sequence.items():
            values = {"sequence": sequence + 1}
            if new_time:
                values["time_sequence"] = sequence + 1
            plain.browse(ids).write(values)
        asked = moved.sudo().mapped("attendee_ids").filtered(
            lambda a: not a.is_organizer and a.reply != "needs_action"
        )  # fmt: skip
        if asked:
            asked.write({"reply": "needs_action", "replied_on": False, "comment": False})

    # ------------------------------------------------------------ repeating
    @api.private
    def _write_again(self, vals: dict[str, Any], scope: str) -> None:
        """A new time or rule for this event and those after it (or the whole series)."""
        self.ensure_one()
        event = self
        if self.series_id and scope == "all":
            event = self.series_id.event_ids.sorted("origin")[:1]
            if event != self:
                vals = event._shifted(self, vals)
        weekday = event._local_start().weekday()
        source, before = event.series_id.sudo(), event.origin
        if source and event.repeat_end == "count" and REPEATING.isdisjoint(vals):
            # those before this one count too
            rule = Rule.parse(source.rule).starts(source.start, zone(source.tz))
            past = sum(1 for _ in itertools.takewhile(lambda start: start < before, rule))
            vals = {**vals, "repeat_count": max(1, event.repeat_count - past)}
        event._write_events(vals, "one")
        now = event._local_start().weekday()
        if now != weekday and event.repeat == "weekly" and event[DAYS[weekday]]:
            # moved to another day of the week, and its rule with it
            event.sudo().with_context(agenda_plain=True).write(
                {DAYS[weekday]: False, DAYS[now]: True}
            )
        event._repeat()

    @api.private
    def _shifted(self, moved: Any, vals: dict[str, Any]) -> dict[str, Any]:
        """``vals`` of event ``moved``, with its new times as those of this event: moved by as
        much, in local time."""
        result = dict(vals)
        whole = vals.get("all_day", moved.all_day)
        target = zone("UTC" if whole else vals.get("tz") or moved.tz)
        for name in ("start", "stop"):
            if name in vals:
                moment = fields.Datetime.to_datetime(vals[name])
                if moment is None:
                    raise ValidationError(_("An event has a start and an end."))
                new = to_local(moment, target)
                by = new - to_local(moved[name], moved._zone())
                result[name] = to_utc(to_local(self[name], self._zone()) + by, target)
        return result

    @api.private
    def _rule(self) -> Rule | None:
        """The recurrence rule the form describes; ``None`` without one."""
        self.ensure_one()
        start = self._local_start()
        every = self.repeat_every
        if self.repeat == "none":
            return None
        if self.repeat == "custom":
            try:
                return Rule.parse(self.repeat_rule or "")
            except ValueError as exc:
                raise ValidationError(_("The rule cannot be read: {exc}.", exc=exc)) from None
        if not 1 <= every <= 1000:
            raise ValidationError(
                _("An event repeats every 1 to 1000 days, weeks, months or years.")
            )
        parts = {"daily": "DAILY", "weekly": "WEEKLY", "yearly": "YEARLY"}
        text = f"FREQ={parts.get(self.repeat, 'MONTHLY')};INTERVAL={every}"
        if self.repeat == "weekly":
            days = [i for i, name in enumerate(DAYS) if self[name]] or [start.weekday()]
            if start.weekday() not in days:
                raise ValidationError(
                    _(
                        "The first event is on a {start:%A}: choose that day too, or begin on another day.",
                        start=start,
                    )
                )
            text += ";BYDAY=" + ",".join(WEEKDAYS[i] for i in days)
        elif self.repeat == "monthly":
            text += f";BYMONTHDAY={start.day}"
        elif self.repeat == "monthly_weekday":
            position = (start.day - 1) // 7 + 1
            text += f";BYDAY={position if position < 5 else -1}{WEEKDAYS[start.weekday()]}"
        if self.repeat_end == "count":
            if not 1 <= (self.repeat_count or 0) <= 1000:
                raise ValidationError(_("An event can repeat 1 to 1000 times."))
            text += f";COUNT={self.repeat_count}"
        elif self.repeat_end == "until":
            if not self.repeat_until or self.repeat_until < start.date():
                raise ValidationError(_("The last day is not before the first event."))
            text += f";UNTIL={self.repeat_until:%Y%m%d}T235959"
        return Rule.parse(text)

    @api.private
    def _repeat(self) -> None:
        """Make the events after this one again by its rule. What came before it in its series
        stays as it was, in a series that ends there."""
        self.ensure_one()
        event = self.sudo().with_context(agenda_plain=True)
        rule = event._rule()
        old = event.series_id
        uid = event.uid
        if old:
            later = old.event_ids.filtered(lambda e: e.origin > event.origin)
            self.browse(later.ids).check_access("write")
            first = not old.event_ids.filtered(lambda e: e.origin < event.origin)
            before, uid = event.origin, old.uid
            later.unlink()
            event.write({"series_id": False, "origin": False})
            if first:
                old.unlink()
            else:
                old._end(before)
                uid = f"{uuid.uuid4()}@modora"  # new to those who know the other series
                event.attendee_ids.write({"sent_sequence": -1})
        if rule is None:
            event.write({"uid": uid, "origin": False})
            return
        start = event._local_start()
        length = int((event.stop - event.start).total_seconds() // 60)
        new = event.env["agenda.series"].create({
            "rule": str(rule), "start": start, "minutes": length, "all_day": event.all_day,
            "tz": event.tz, "uid": uid, "made_until": start,
        })  # fmt: skip
        event.write({"series_id": new.id, "origin": start})
        new._make_events(event)

    @api.private
    def _shared_values(self) -> dict[str, Any]:
        self.ensure_one()
        return {
            name: (self[name].id if self._fields[name].type == "many2one" else self[name])
            for name in SHARED
        }

    @api.private
    def _attendee_values(self) -> list[dict[str, Any]]:
        self.ensure_one()
        return [
            {"contact_id": a.contact_id.id, "is_organizer": a.is_organizer, "reply": a.reply,
             "sent_sequence": a.sent_sequence}
            for a in self.attendee_ids
        ]  # fmt: skip

    @api.private
    def _differs(self, other: Any) -> bool:
        """Whether this event of a series is not as the rule and ``other`` say."""
        length = timedelta(minutes=self.series_id.minutes)
        at = to_utc(self.origin, self._zone())
        return (
            (self.start, self.stop) != (at, at + length) or self.state != other.state
            or any(self[name] != other[name] for name in ("name", "place", "url", "note", "show_as"))
        )  # fmt: skip

    def action_end_series(self) -> bool:
        """This event is the last one of its series."""
        self.ensure_one()
        self.check_access("write")
        series_ = self.sudo().series_id
        if not series_:
            raise UserError(_("This event does not repeat."))
        later = series_.event_ids.filtered(lambda e: e.origin > self.origin)
        self.browse(later.ids).check_access("write")
        told = later.mapped("attendee_ids").filtered(lambda a: a.sent_sequence >= 0)
        later.with_context(agenda_plain=True).unlink()
        series_._end(self.origin + timedelta(seconds=1), tell=told.mapped("contact_id"))
        return True

    def unlink(self) -> bool:
        if not self._plain():
            now = fields.Datetime.now()
            for event in self.sudo():
                if event.state == "confirmed" and event.until > now and any(
                    a.sent_sequence >= 0 for a in event.attendee_ids
                ):  # fmt: skip
                    raise UserError(
                        _(
                            "People were invited to {event}: cancel it first, so they are told.",
                            event=event.name,
                        )
                    )
            for series_ in self.sudo().mapped("series_id"):
                gone = self.filtered(lambda e, s=series_: e.series_id == s)
                series_._skip(gone.mapped("origin"))
        return super().unlink()

    # ------------------------------------------------------------ inviting
    @api.private
    def _ics_uid(self) -> str:
        self.ensure_one()
        return self.series_id.uid or self.uid

    @api.private
    def _untold(self) -> Any:
        """The attendees to send an invitation or an update to."""
        return self.attendee_ids.filtered(
            lambda a: not a.is_organizer and a.contact_id.email
            and a.sent_sequence != a.event_id.sequence
        )  # fmt: skip

    @api.tool(confirm=True, listed=True)
    def action_invite(self) -> bool:
        """Email the attendees who do not know this event as it is now: an invitation, or an
        update. Of a repeated event they get the whole series, or only this event when it is
        the only thing new to them."""
        self.check_access("write")
        for event in self:
            if event.state != "confirmed":
                raise UserError(_("This event is cancelled."))
            untold = event._untold()
            if not untold:
                without = event.attendee_ids.filtered(lambda a: not a.contact_id.email)
                raise UserError(
                    _("No email address: {mapped}.", mapped=', '.join(without.mapped('contact_id.name')))
                    if without else _("Every attendee has been told already.")
                )  # fmt: skip
            whole = untold.browse()
            if event.series_id:
                everywhere = event.series_id.event_ids.mapped("attendee_ids")
                knows = {a.contact_id.id for a in everywhere
                         if a.sent_sequence == a.event_id.sequence}  # fmt: skip
                whole = untold.filtered(lambda a, knows=knows: a.contact_id.id not in knows)
            for some, all_events in ((whole, True), (untold - whole, False)):
                for known in (True, False):  # an update reads differently from an invitation
                    group = some.filtered(lambda a, k=known: (a.sent_sequence >= 0) == k)
                    if group:
                        event._send_calendar("REQUEST", group, whole=all_events)
        return True

    @api.private
    def _send_calendar(self, method: str, attendees: Any, *, whole: bool) -> None:
        """Email ``attendees`` this event (the ``whole`` series) as a calendar; they then count
        as told."""
        self.ensure_one()
        event = self.sudo()
        people = attendees.sudo().filtered(lambda a: a.contact_id.email and not a.is_organizer)
        if not people:
            return
        build = series if whole and event.series_id else one_event
        text = str(build(event, method, people))
        updated = any(a.sent_sequence >= 0 for a in people)
        title = (_("Cancelled") if method == "CANCEL" else _("Updated") if updated
                 else _("Invitation"))  # fmt: skip
        organizer = event.user_id
        sender = email.utils.formataddr((organizer.name or "", organizer.email)) if organizer.email else None  # fmt: skip
        message = self._message_post(
            body_html=event._invitation_html(whole and bool(event.series_id)),
            subject=f"{title}: {event.name}",
            recipient_ids=people.mapped("contact_id").ids,
            email_from=sender,
        )
        message.sudo().write({"calendar_method": method, "calendar": text})
        if method == "REQUEST":
            contacts = people.mapped("contact_id")
            events = event.series_id.event_ids if whole and event.series_id else event
            by_sequence: dict[int, Any] = defaultdict(event.env["agenda.attendee"].browse)
            for attendee in events.mapped("attendee_ids"):
                if attendee.contact_id in contacts:
                    by_sequence[attendee.event_id.sequence] |= attendee
            for sequence, rows in by_sequence.items():
                rows.write({"sent_sequence": sequence})

    @api.private
    def _when(self) -> str:
        """The time of the event as text, with its time zone."""
        self.ensure_one()
        lang = self.env.lang
        if self.all_day:
            first, last = self.start.date(), self.stop.date()
            return f"{first:%Y-%m-%d}" + (f" - {last:%Y-%m-%d}" if last != first else "")
        zone_ = self._zone()
        same_day = to_local(self.start, zone_).date() == to_local(self.stop, zone_).date()
        begins = format_datetime(self.start, lang, self.tz, "medium")
        ends = (f"{to_local(self.stop, zone_):%H:%M}" if same_day
                else format_datetime(self.stop, lang, self.tz, "medium"))  # fmt: skip
        return f"{begins} - {ends} ({self.tz})"

    @api.private
    def _invitation_html(self, whole: bool) -> str:
        lines = [self.name, self._when() + (f" ({_('repeats')})" if whole else "")]
        lines += [self.place] if self.place else []
        lines += [self.url] if self.url else []
        return text_to_html("\n".join(lines)) + (self.note or "")

    def action_cancel(self) -> bool:
        """Cancel the events; those who were invited get an email."""
        self.check_access("write")
        for event in self.filtered(lambda e: e.state == "confirmed"):
            told = event.attendee_ids.filtered(lambda a: a.sent_sequence >= 0)
            plain = event.sudo().with_context(agenda_plain=True)
            plain.write({"state": "cancelled", "sequence": event.sequence + 1})
            event._send_calendar("CANCEL", told, whole=False)
        return True

    def action_cancel_series(self) -> bool:
        """Cancel the whole series; those who were invited get one email."""
        self.ensure_one()
        self.check_access("write")
        source = self.sudo().series_id
        events = source.event_ids.filtered(lambda e: e.state == "confirmed")
        if not events:
            raise UserError(_("This event does not repeat."))
        self.browse(events.ids).check_access("write")
        told = events.mapped("attendee_ids").filtered(lambda a: a.sent_sequence >= 0)
        top = max(events.mapped("sequence")) + 1
        events.with_context(agenda_plain=True).write({"state": "cancelled", "sequence": top})
        source.ended = True
        contacts = told.mapped("contact_id")
        self._send_calendar(
            "CANCEL", self.attendee_ids.filtered(lambda a: a.contact_id in contacts), whole=True
        )
        return True

    # ------------------------------------------------------------ reminders
    @api.private
    def _expect_reminders(self) -> None:
        """Reminders due before the scheduled action looks for certain get a run of their own: it
        rests until the first reminder it knows of, for an hour at most."""
        limit = fields.Datetime.now() + timedelta(hours=2)
        soon = [e.remind_at for e in self if e.remind_at and e.remind_at < limit]
        if soon and self.env["sys.cron"]._is_on("agenda.event", "_cron_remind"):
            self.browse().sudo().with_delay(
                eta=min(soon), priority=5, queue="cron", description="Remind of meetings"
            )._cron_remind()

    @api.private
    def _reminder_needed(self) -> datetime | None:
        first = self.sudo().search([("remind_at", "!=", False)], order="remind_at, id", limit=1)
        return first.remind_at or None

    @api.private
    @api.needed("_reminder_needed")
    def _cron_remind(self) -> int:
        """Remind people of what begins soon; returns how many were."""
        now = fields.Datetime.now()
        su = self.sudo().with_context(agenda_plain=True)
        due = su.search([("remind_at", "<=", now)], order="start, id")
        soon = due.filtered(lambda e: e.start > now - LATE)
        paths = soon._reminder_paths()
        items = [
            {
                "user_id": user.id, "kind": "reminder", "res_model": event._name,
                "res_id": event.id, "record_name": event.place or event.name,
                "summary": _for(user.lang, "{event} begins {when}", event=event.name,
                                when=_in_time(event.start - now, user.lang)),
                **({"url": paths[event.id]} if event.id in paths else {}),
            }
            for event in soon for user in event._users()
        ]  # fmt: skip
        by_start: dict[datetime, list[int]] = defaultdict(list)
        for event in due:
            by_start[event.start].append(event.id)
        for start, ids in by_start.items():
            su.browse(ids).write({"reminded_for": start})
        self.env["mail.inbox"].sudo()._notify(items)
        return len(items)

    @api.private
    def _users(self) -> Any:
        """The users who take part in this event: not who declined."""
        return self.attendee_ids.filtered(
            lambda a: a.user_id.active and a.reply != "declined"
        ).mapped("user_id")  # fmt: skip

    @api.private
    def _reminder_paths(self) -> dict[int, str]:
        """Where the reminders of these events lead, by event; without one, to the event."""
        return {}

    # ------------------------------------------------------------ answers
    @api.private
    def _reply(self, reply: str) -> bool:
        """The current user's answer, also for the next events of the series they did not
        answer yet."""
        self.ensure_one()
        self.check_access("read")
        su = self.sudo()
        mine = su.attendee_ids.filtered(lambda a: a.user_id.id == self.env.uid)
        if not mine or mine.is_organizer:
            raise UserError(_("You are not invited to this event."))
        if su.series_id:
            events = su.series_id.event_ids.filtered(lambda e: e.origin > su.origin)
            mine |= events.mapped("attendee_ids").filtered(
                lambda a: a.user_id.id == self.env.uid and a.reply == "needs_action"
            )
        mine._answer(reply)
        return True

    def action_accept(self) -> bool:
        """The current user comes."""
        return self._reply("accepted")

    def action_tentative(self) -> bool:
        """The current user may come."""
        return self._reply("tentative")

    def action_decline(self) -> bool:
        """The current user does not come."""
        return self._reply("declined")

    @api.private
    def _message_receive(self, msg: Any) -> Any:
        """An answer of a calendar program is taken before the email is shown."""
        self.sudo()._take_replies(msg)
        return super()._message_receive(msg)

    @api.private
    def _take_replies(self, msg: Any) -> int:
        """Take the calendar answers of an email; returns how many attendees they changed. An
        answer counts from the attendee's own address, and for the time the event has now."""
        self.ensure_one()
        sender = email.utils.parseaddr(str(msg.get("From") or ""))[1].lower()
        taken = 0
        for answer in replies(msg):
            if answer.address != sender:
                _logger.info("%s,%s: %s answers for another address, not taken",
                             self._name, self.id, sender)  # fmt: skip
                continue
            attendees = self._answered(answer.uid, answer.recurrence).mapped("attendee_ids")
            attendees = attendees.filtered(
                lambda a, answer=answer: (a.email or "").lower() == answer.address
                and not a.is_organizer
                and (answer.sequence is None or answer.sequence >= a.event_id.time_sequence)
            )  # fmt: skip
            if attendees:
                attendees._answer(answer.reply, answer.comment)
                taken += len(attendees)
        return taken

    @api.private
    def _answered(self, uid: str, recurrence: date | datetime | None) -> Any:
        """The events an answer is about: this one, one of its series, or all of them."""
        if uid != self._ics_uid():
            return self.browse()
        if not self.series_id:
            return self
        events = self.series_id.event_ids.filtered(lambda e: e.state == "confirmed")
        if recurrence is None:
            return events
        if isinstance(recurrence, datetime):
            if recurrence.tzinfo is not None:
                recurrence = to_local(recurrence.replace(tzinfo=None), zone(self.series_id.tz))
            return events.filtered(lambda e: e.origin == recurrence)
        return events.filtered(lambda e: e.origin.date() == recurrence)

    # ------------------------------------------------------------ free and busy
    @api.private
    def _busy_times(
        self, contact_ids: Sequence[int], start: datetime, stop: datetime, without: Any = None
    ) -> dict[int, list[tuple[datetime, datetime]]]:
        """When contacts are busy between two moments, by contact, in one query. Every event
        counts, those the user may not read too: only the times are told."""
        event = self._sa_table
        attendee = self.env["agenda.attendee"]._sa_table
        self.env.flush_all()
        stmt = (
            sa.select(attendee.c.contact_id, event.c.start, event.c.until)
            .join(event, event.c.id == attendee.c.event_id)
            .where(
                attendee.c.contact_id.in_(list(contact_ids)), attendee.c.reply != "declined",
                event.c.state == "confirmed", event.c.show_as == "busy",
                event.c.start < stop, event.c.until > start,
            )
            .order_by(attendee.c.contact_id, event.c.start)
        )  # fmt: skip
        if without:
            stmt = stmt.where(event.c.id != without)
        result: dict[int, list[tuple[datetime, datetime]]] = {}
        for row in self.env.cr.execute(stmt).all():
            contact, begins, ends = tuple(row)
            times = result.setdefault(contact, [])
            if times and begins <= times[-1][1]:
                times[-1] = (times[-1][0], max(times[-1][1], ends))
            else:
                times.append((begins, ends))
        return result

    @api.readonly
    @api.tool(listed=True)
    def free_busy(self, contact_ids: list[int], start: str, stop: str) -> dict[str, list[list[str]]]:  # fmt: skip
        """When contacts are busy between ``start`` and ``stop`` (UTC): ``{contact id: [[from,
        to], …]}``, times that touch joined. Titles are not told."""
        if not self._access_info("read")[0]:
            self.check_access("read")
        begins, ends = fields.Datetime.to_datetime(start), fields.Datetime.to_datetime(stop)
        if begins is None or ends is None or ends <= begins:
            raise UserError(_("Give the time to look at, from start to stop."))
        if len(contact_ids) > 200 or ends - begins > timedelta(days=100):
            raise UserError(_("At most 200 contacts and 100 days at once."))
        busy = self._busy_times([int(i) for i in contact_ids], begins, ends)
        return {
            str(contact): [[f"{a:%Y-%m-%d %H:%M:%S}", f"{b:%Y-%m-%d %H:%M:%S}"] for a, b in times]
            for contact, times in busy.items()
        }

    # ------------------------------------------------------------ the record and the activity
    @api.readonly
    def action_open_record(self) -> dict[str, Any]:
        """Open the record the event is about."""
        self.ensure_one()
        if not self.record_name:
            raise UserError(_("This event is not about a record you can open."))
        path = self.env["sys.action"]._record_paths(self.res_model, [self.res_id])
        if not path:
            raise UserError(_("These records have no screen of their own."))
        return {"type": "url", "url": path[self.res_id], "target": "self"}

    @api.private
    def _move_activities(self) -> None:
        """The activity an event was planned as is due on its day."""
        activities = self.env["mail.activity"].sudo().search([("event_id", "in", self.ids)])
        for activity in activities:
            day = activity.event_id._local_start().date()
            if activity.date_deadline != day:
                activity.with_context(agenda_moved=True).write({"date_deadline": day})

    # ------------------------------------------------------------ views
    @view(id="event_calendar", type="calendar")
    def _view_calendar(self) -> Any:
        return ui.calendar(
            ui.field("user_id", filter=True), ui.field("place"),
            ui.field("record_name"), ui.field("state"),
            date_start="start", date_stop="stop", all_day="all_day", color="user_id",
            mode="week",
        )  # fmt: skip

    @view(id="event_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("name"), ui.field("start"), ui.field("stop"), ui.field("place"),
            ui.field("record_name"), ui.field("user_id"), ui.field("accepted_count"),
            ui.field("state", widget="badge"), ui.field("repeat", optional="hide"), ui.custom_fields(),
        )  # fmt: skip

    @view(id="event_form", type="form")
    def _view_form(self) -> Any:
        weekly = "repeat != 'weekly'"
        return ui.form(
            ui.header(
                ui.button("action_accept", string="Accept", class_="primary",
                          invisible="not my_reply or my_reply == 'accepted' or state != 'confirmed'"),
                ui.button("action_tentative", string="Maybe",
                          invisible="not my_reply or my_reply == 'tentative' or state != 'confirmed'"),
                ui.button("action_decline", string="Decline",
                          invisible="not my_reply or my_reply == 'declined' or state != 'confirmed'"),
                ui.button("action_invite", string="Send invitations", class_="primary",
                          invisible="not to_send or not id"),
                ui.button("action_cancel", string="Cancel the event",
                          invisible="state != 'confirmed' or not id",
                          confirm="Cancel this event? Those who were invited are told by email."),
                ui.button("action_end_series", string="End the series here",
                          invisible="not series_id or state != 'confirmed'",
                          confirm="Delete the events after this one?"),
                ui.button("action_cancel_series", string="Cancel the series",
                          invisible="not series_id or state != 'confirmed'",
                          confirm="Cancel every event of this series? Those who were invited are "
                                  "told by email."),
                ui.field("state", widget="statusbar"),
            ),
            ui.sheet(
                ui.stat_buttons(
                    ui.stat_button("action_open_record", string="About", icon="doc",
                                   invisible="not record_name"),
                ),
                ui.group(
                    ui.group(
                        ui.field("name", placeholder="Title"),
                        ui.field("all_day"),
                        ui.field("start"), ui.field("stop"),
                        ui.field("busy_note", invisible="not busy_note"),
                        ui.field("tz", invisible="all_day"), ui.custom_fields(),
                        name="when",
                    ),
                    ui.group(
                        ui.field("place"), ui.field("url", placeholder="https://"),
                        ui.field("record_name", invisible="not record_name"),
                        ui.field("user_id"), ui.field("show_as"), ui.field("private"),
                        ui.field("remind", invisible="all_day"),
                        ui.field("my_reply", invisible="not my_reply"),
                        ui.field("to_send", invisible="1"),
                        ui.field("series_id", invisible="1"),
                        ui.field("res_model", invisible="1"), ui.field("res_id", invisible="1"),
                        name="where",
                    ),
                ),
                ui.notebook(
                    ui.page("Attendees", ui.field("attendee_ids", nolabel=True)(
                        ui.list(ui.field("contact_id"), ui.field("email", readonly=True),
                                ui.field("reply", widget="badge", readonly=True),
                                ui.field("comment", readonly=True, optional="hide"), ui.custom_fields(),
                                editable="bottom")), name="attendees"),
                    ui.page("Description", ui.field("note", nolabel=True), name="description"),
                    ui.page("Repeat", ui.group(
                        ui.group(
                            ui.field("repeat"),
                            ui.field("repeat_every", invisible="repeat in ('none', 'custom')"),
                            ui.field("repeat_rule", invisible="repeat != 'custom'"),
                            ui.field("repeat_end", invisible="repeat in ('none', 'custom')"),
                            ui.field("repeat_count",
                                     invisible="repeat in ('none', 'custom') or repeat_end != 'count'"),
                            ui.field("repeat_until",
                                     invisible="repeat in ('none', 'custom') or repeat_end != 'until'"),
                            ui.field("apply_to", invisible="not series_id"),
                            name="rule",
                        ),
                        ui.group(*(ui.field(day, invisible=weekly) for day in DAYS), name="days"),
                    ), name="repeat"),
                ),
            ),
            ui.chatter(),
        )  # fmt: skip

    @view(id="event_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name"), ui.field("place"), ui.field("user_id"),
            ui.filter("mine", "My events", domain="[('attendee_ids.user_id', '=', uid)]"),
            ui.filter("unanswered", "To answer",
                      domain="[('attendee_ids', 'any', [('user_id', '=', uid), "
                             "('reply', '=', 'needs_action')])]"),
            ui.separator(),
            ui.filter("confirmed", "Not cancelled", domain="[('state', '=', 'confirmed')]"),
            ui.group_by("user_id"), ui.group_by("state"), ui.custom_fields(),
        )  # fmt: skip


def _in_time(left: timedelta, lang: str | None = None) -> str:
    """``now``, ``in 10 minutes``, ``in 1 hour``, ``in 1 day`` (in the language ``lang``)."""
    from babel.dates import format_timedelta

    minutes = max(0, round(left.total_seconds() / 60))
    if not minutes:
        return _for(lang, "now")
    return format_timedelta(timedelta(minutes=minutes), granularity="minute", threshold=1,
                            add_direction=True, locale=lang or "en_US")  # fmt: skip
