# SPDX-License-Identifier: Apache-2.0
"""Events as calendar files: the invitations sent by email, the replies to them, the feed."""

from __future__ import annotations

import email.utils
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from email.message import Message
from typing import Any
from zoneinfo import ZoneInfo

from modora.orm import fields
from modora.tools import ics
from modora.tools.html import html_to_text
from modora.tools.rrule import Rule

PARTSTAT = {
    "needs_action": "NEEDS-ACTION",
    "accepted": "ACCEPTED",
    "tentative": "TENTATIVE",
    "declined": "DECLINED",
}
REPLIES = {value: key for key, value in PARTSTAT.items()}


def zone(name: str | None) -> ZoneInfo:
    """The time zone called ``name``; UTC when it is empty or unknown."""
    try:
        return ZoneInfo(name or "UTC")
    except (KeyError, ValueError, OSError):  # ZoneInfoNotFoundError is a KeyError
        return ZoneInfo("UTC")


def to_local(moment: datetime, tz: ZoneInfo) -> datetime:
    """A stored (UTC) datetime in the time of ``tz``, naive."""
    return moment.replace(tzinfo=UTC).astimezone(tz).replace(tzinfo=None)


def to_utc(moment: datetime, tz: ZoneInfo) -> datetime:
    """A naive time of ``tz`` as it is stored (UTC)."""
    return moment.replace(tzinfo=tz).astimezone(UTC).replace(tzinfo=None)


# ---------------------------------------------------------------- writing
def organizer(event: Any) -> tuple[str, str]:
    """The name and address of who invites: the address replies are read at when there is one
    (``mail.inbound_domain``), else the organizer's own."""
    from modora.addons.mail.models.route import reply_address

    user = event.user_id
    address = reply_address(event.env, event._name, event.id) or user.email
    if not address:
        address = email.utils.parseaddr(event.env["mail.message"]._default_sender())[1]
    return user.name or "", address


def component(event: Any, *, uid: str | None = None, invited: bool = True) -> ics.Component:
    """The ``VEVENT`` of one event, at its own time. ``invited``: with the organizer and the
    attendees."""
    item = ics.Component("VEVENT")
    item.add("UID", uid or event._ics_uid())
    item.add("SEQUENCE", str(event.sequence))
    item.moment("DTSTAMP", fields.Datetime.now())
    if event.all_day:
        item.moment("DTSTART", event.start.date())
        item.moment("DTEND", event.stop.date() + timedelta(days=1))
    else:
        item.moment("DTSTART", event.start)
        item.moment("DTEND", event.stop)
    _describe(item, event)
    if invited:
        _people(item, event)
    return item


def _describe(item: ics.Component, event: Any) -> None:
    item.text("SUMMARY", event.name)
    item.text("LOCATION", event.place)
    item.text("DESCRIPTION", html_to_text(event.note or "").strip())
    if event.url:
        item.add("URL", event.url)
    item.add("STATUS", "CANCELLED" if event.state == "cancelled" else "CONFIRMED")
    item.add("TRANSP", "TRANSPARENT" if event.show_as == "free" else "OPAQUE")


def _people(item: ics.Component, event: Any) -> None:
    name, address = organizer(event)
    item.add("ORGANIZER", f"mailto:{address}", cn=name or None)
    for attendee in event.attendee_ids:
        if not attendee.email or attendee.is_organizer:
            continue
        item.add(
            "ATTENDEE", f"mailto:{attendee.email}", cn=attendee.contact_id.name or None,
            role="REQ-PARTICIPANT", partstat=PARTSTAT[attendee.reply], rsvp="TRUE",
        )  # fmt: skip


def one_event(event: Any, method: str, attendees: Any = None) -> ics.Component:
    """The calendar of an invitation to one event, or to one event of a series."""
    calendar = ics.calendar(method)
    item = component(event)
    if event.series_id:
        _recurrence_id(item, event, None)
    calendar.children.append(item)
    if method == "CANCEL":
        _cancelled(item, attendees)
    return calendar


def series(event: Any, method: str, attendees: Any = None) -> ics.Component:
    """The calendar of an invitation to a series: the rule with the values of ``event``, then
    each event that differs from it."""
    source = event.series_id
    tz = None if source.all_day else zone(source.tz)
    calendar = ics.calendar(method)
    events = source.event_ids.sorted("origin")
    if tz:
        calendar.children.append(ics.timezone(tz, source.start, events[-1:].origin or source.start))
    main = ics.Component("VEVENT")
    main.add("UID", source.uid)
    main.add("SEQUENCE", str(max(events.mapped("sequence"), default=0)))
    main.moment("DTSTAMP", fields.Datetime.now())
    length = timedelta(minutes=source.minutes)
    if tz is None:
        main.moment("DTSTART", source.start.date())
        main.moment("DTEND", (source.start + length).date() + timedelta(days=1))
    else:
        main.moment("DTSTART", source.start, tz)
        main.moment("DTEND", source.start + length, tz)
    main.add("RRULE", _rule_text(source, tz))
    for skipped in source.skipped or []:
        moment = datetime.fromisoformat(skipped)
        main.moment("EXDATE", moment if tz else moment.date(), tz)
    _describe(main, event)
    _people(main, event)
    calendar.children.append(main)
    if method == "CANCEL":
        _cancelled(main, attendees)
        return calendar
    for other in events:
        if other._differs(event):
            item = component(other)
            _recurrence_id(item, other, tz)
            calendar.children.append(item)
    return calendar


def _recurrence_id(item: ics.Component, event: Any, tz: ZoneInfo | None) -> None:
    if event.series_id.all_day:
        item.moment("RECURRENCE-ID", event.origin.date())
    elif tz:
        item.moment("RECURRENCE-ID", event.origin, tz)
    else:
        item.moment("RECURRENCE-ID", to_utc(event.origin, zone(event.series_id.tz)))


def _rule_text(source: Any, tz: ZoneInfo | None) -> str:
    """The rule as calendar programs want it: its end in UTC, or a date for whole days."""
    rule = Rule.parse(source.rule)
    text = str(rule)
    if rule.until and not rule.until.tzinfo:
        until = f"{rule.until:%Y%m%dT%H%M%S}"
        utc = f"{to_utc(rule.until, tz):%Y%m%dT%H%M%S}Z" if tz else f"{rule.until:%Y%m%d}"
        text = text.replace(f"UNTIL={until}", f"UNTIL={utc}")
    return text


def _cancelled(item: ics.Component, attendees: Any) -> None:
    """The form of a cancellation: only those it is for."""
    keep = {f"mailto:{a.email}" for a in attendees or ()}
    item.properties = [
        prop for prop in item.properties
        if prop.name != "STATUS" and (prop.name != "ATTENDEE" or prop.value in keep)
    ]  # fmt: skip
    item.add("STATUS", "CANCELLED")


def feed(events: Iterable[Any], name: str, host: str) -> ics.Component:
    """The calendar of a user's events, one ``VEVENT`` each."""
    calendar = ics.calendar()
    calendar.text("NAME", name)
    calendar.text("X-WR-CALNAME", name)
    calendar.add("REFRESH-INTERVAL", "PT1H", VALUE="DURATION")
    for event in events:
        # its own identity: the invitation of the same meeting may be in that calendar too
        calendar.children.append(
            component(event, uid=f"event-{event.id}@{host}", invited=False)
        )  # fmt: skip
    return calendar


# ---------------------------------------------------------------- reading
@dataclass(frozen=True)
class Reply:
    """One answer to an invitation."""

    uid: str
    address: str
    reply: str
    comment: str | None
    sequence: int | None
    recurrence: date | datetime | None


def replies(msg: Message) -> list[Reply]:
    """The answers in an email: those of its calendar parts with ``METHOD:REPLY``."""
    found: dict[tuple[str, str, Any], Reply] = {}
    for part in msg.walk():
        kind = part.get_content_type()
        named = (part.get_filename() or "").lower().endswith(".ics")
        if kind not in ("text/calendar", "application/ics") and not named:
            continue
        payload = part.get_payload(decode=True)
        if not isinstance(payload, bytes):
            continue
        try:
            text = payload.decode(part.get_content_charset() or "utf-8", "replace")
            calendar = ics.parse(text)
        except (ValueError, LookupError):
            continue
        method = calendar.get("METHOD")
        if method is None or method.value.strip().upper() != "REPLY":
            continue
        for item in calendar.children:
            for answer in _answers(item):
                found[(answer.uid, answer.address, answer.recurrence)] = answer
    return list(found.values())


def _answers(item: ics.Component) -> Iterable[Reply]:
    uid = item.get("UID")
    if item.name != "VEVENT" or uid is None:
        return
    recurrence, sequence, comment = item.get("RECURRENCE-ID"), item.get("SEQUENCE"), item.get("COMMENT")  # fmt: skip
    try:
        moment = recurrence.moment() if recurrence else None
        number = int(sequence.value) if sequence else None
    except ValueError:
        return
    for attendee in item.all("ATTENDEE"):
        reply = REPLIES.get(attendee.params.get("PARTSTAT", "").upper())
        scheme, _, address = attendee.value.strip().partition(":")
        if reply and reply != "needs_action" and scheme.lower() == "mailto" and address:
            yield Reply(uid.value.strip(), address.strip().lower(), reply,
                        comment.text().strip() if comment else None, number, moment)  # fmt: skip
