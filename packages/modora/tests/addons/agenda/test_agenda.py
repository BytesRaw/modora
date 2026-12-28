# SPDX-License-Identifier: Apache-2.0
# pyright: reportOptionalMemberAccess=false
"""P13.10: events, repetition, invitations and replies by email, free/busy, meeting activities
and the calendar feed."""

from __future__ import annotations

import email
import email.policy
from datetime import UTC, date, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path

import pytest
import sqlalchemy as sa
from starlette.testclient import TestClient

from modora.config import Config
from modora.exceptions import AccessError, UserError, ValidationError
from modora.http import Server, StaticDatabases
from modora.modules import Loader, Registries
from modora.orm import Command, Environment
from modora.orm.fields import Datetime
from modora.tests import assert_query_count, run_jobs
from modora.tools import ics, sql

DOMAIN = "in.example.com"
NEXT = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
NEXT += timedelta(days=7 - NEXT.weekday())  # next Monday


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return NEXT + timedelta(days=day, hours=hour, minutes=minute)


@pytest.fixture(scope="module")
def registry(install_modules):
    with install_modules("agenda", with_demo=True) as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        env = Environment(cr, 1, {"lang": "en_US"}, su=True)
        config = env["sys.config"]
        config.set_param("mail.inbound_domain", DOMAIN)
        config.set_param("mail.transport", "file")
        env.ref("base.user_demo").write({"tz": "UTC", "email": "demo@example.com"})
        yield env
    finally:
        cr.close()


@pytest.fixture
def demo(env):
    return env.ref("base.user_demo")


@pytest.fixture
def alice(env):
    return env["contact.contact"].create({"name": "Alice Ngo", "email": "Alice@Client.example"})


@pytest.fixture
def events(env, demo):
    """The events, as the demo user sees them."""
    return env["agenda.event"].with_user(demo).with_context(lang="en_US")


def outbox(env) -> list[EmailMessage]:
    """The emails sent since the last call."""
    folder = Path(env.registry.data_dir) / "mail" / env.registry.database.name
    for old in folder.glob("*.eml") if folder.exists() else ():
        old.unlink()
    run_jobs(env)
    files = sorted(folder.glob("*.eml")) if folder.exists() else []
    return [email.message_from_bytes(f.read_bytes(), policy=email.policy.default) for f in files]


def calendar_of(msg: EmailMessage) -> ics.Component:
    (part,) = [p for p in msg.walk() if p.get_content_type() == "text/calendar"]
    calendar = ics.parse(part.get_content())
    assert part.get_param("method") == calendar.get("METHOD").value
    (file,) = [p for p in msg.walk() if p.get_content_type() == "application/ics"]
    assert ics.parse(file.get_content().decode()).get("METHOD").value == part.get_param("method")
    return calendar


def meetings(calendar: ics.Component) -> list[ics.Component]:
    return [c for c in calendar.children if c.name == "VEVENT"]


def answer(invitation: EmailMessage, sender: str, partstat: str, *, attendee: str | None = None,
           recurrence: str | None = None, comment: str | None = None) -> bytes:  # fmt: skip
    """What a calendar program sends when an invitation is answered."""
    event = meetings(calendar_of(invitation))[0]
    organizer = event.get("ORGANIZER").value.removeprefix("mailto:")
    lines = ["BEGIN:VCALENDAR", "PRODID:-//A mail client//EN", "VERSION:2.0", "METHOD:REPLY",
             "BEGIN:VEVENT", f"UID:{event.get('UID').value}",
             f"SEQUENCE:{event.get('SEQUENCE').value}",
             *([f"RECURRENCE-ID:{recurrence}"] if recurrence else []),
             f'ATTENDEE;CUTYPE=INDIVIDUAL;PARTSTAT={partstat};CN="Ngo, Alice":mailto:{attendee or sender}',
             *([f"COMMENT:{comment}"] if comment else []),
             "END:VEVENT", "END:VCALENDAR", ""]  # fmt: skip
    msg = EmailMessage()
    msg["From"] = f"Alice Ngo <{sender}>"
    msg["To"] = organizer
    msg["Subject"] = f"{partstat.title()}: {invitation['Subject']}"
    msg["Message-ID"] = f"<{partstat}-{recurrence}-{id(msg)}@client.example>"
    msg.set_content(f"Alice Ngo has {partstat.lower()} this invitation.")
    msg.add_alternative("\r\n".join(lines), subtype="calendar", params={"method": "REPLY"})
    return bytes(msg)


def test_an_invitation_sent_from_a_contact_is_accepted_from_a_mail_client(env, events, alice, demo):
    # "New" in the contact's meetings
    action = env["sys.action"].load_action("agenda.action_contact_events")
    assert action["path"] == "contact-meetings"
    new = events.with_context(default_res_model="contact.contact", default_res_id=alice.id)
    defaults = new.default_get(["attendee_ids", "res_model", "res_id", "start", "stop"])
    assert (defaults["res_model"], defaults["res_id"]) == ("contact.contact", alice.id)
    event = events.create({**defaults, "name": "Kick-off, plan & budget", "start": at(1, 9),
                           "stop": at(1, 10), "place": "Room 1; second floor"})  # fmt: skip
    assert event.record_name == alice.display_name
    assert alice.meeting_count == 1
    assert [(a.contact_id.name, a.reply) for a in event.attendee_ids] == [
        ("Alice Ngo", "needs_action"), (demo.name, "accepted"),
    ]  # fmt: skip
    assert event.to_send

    event.action_invite()
    assert not event.to_send
    (sent,) = outbox(env)
    assert sent["To"].addresses[0].addr_spec == "Alice@Client.example"
    assert sent["From"].addresses[0].addr_spec == "demo@example.com"
    assert sent["Subject"] == "Invitation: Kick-off, plan & budget"
    (item,) = meetings(calendar_of(sent))
    assert item.get("SUMMARY").text() == "Kick-off, plan & budget"
    assert item.get("LOCATION").text() == "Room 1; second floor"
    assert item.get("DTSTART").value == f"{at(1, 9):%Y%m%dT%H%M%S}Z"
    assert item.get("DTEND").value == f"{at(1, 10):%Y%m%dT%H%M%S}Z"
    assert item.get("ATTENDEE").params["PARTSTAT"] == "NEEDS-ACTION"
    organizer = item.get("ORGANIZER").value
    assert organizer.startswith("mailto:reply+agenda.event-")
    assert organizer.endswith(DOMAIN)

    # the mail client answers the organizer's address
    result = env["mail.route"]._receive(
        answer(sent, "alice@client.example", "ACCEPTED", comment="See you\\, there")
    )
    assert (result["action"], result["res_id"]) == ("reply", event.id)
    env.cr.precommit.run()  # pages showing the event are told
    told = env["sys.bus"].search(
        [("channel", "=", "records:agenda.event")], order="id desc", limit=1
    )
    assert event.id in told.message["payload"]["ids"]
    guest = event.attendee_ids.filtered(lambda a: not a.is_organizer)
    assert (guest.reply, guest.comment) == ("accepted", "See you, there")
    assert guest.replied_on
    assert event.accepted_count == 2
    emails = [m for m in event.message_fetch()["messages"] if m["message_type"] == "email"]
    assert "has accepted" in emails[0]["body"]
    (notice,) = env["mail.inbox"].search([("res_model", "=", "agenda.event"), ("res_id", "=", event.id)])  # fmt: skip
    assert (notice.user_id, notice.summary) == (demo, "Alice Ngo accepted Kick-off, plan & budget")

    # nobody answers for another, and an attendee nobody invited is not taken
    assert env["mail.route"]._receive(answer(sent, "eve@evil.example", "DECLINED",
                                             attendee="alice@client.example"))["action"] == "reply"  # fmt: skip
    env["mail.route"]._receive(answer(sent, "eve@evil.example", "ACCEPTED"))
    assert guest.reply == "accepted"
    assert len(event.attendee_ids) == 2


def test_a_new_time_asks_again_and_a_cancellation_is_told(env, events, alice):
    event = events.create({"name": "Review", "start": at(1, 9), "stop": at(1, 10),
                           "attendee_ids": [Command.create({"contact_id": alice.id})]})  # fmt: skip
    event.write({"place": "Room 1"})
    assert event.sequence == 0  # nobody knew it yet
    event.action_invite()
    (invitation,) = outbox(env)
    env["mail.route"]._receive(answer(invitation, "alice@client.example", "TENTATIVE"))
    guest = event.attendee_ids.filtered(lambda a: not a.is_organizer)
    assert guest.reply == "tentative"

    event.write({"place": "Room 2"})
    assert (event.sequence, event.to_send, guest.reply) == (1, True, "tentative")
    event.write({"start": at(1, 11), "stop": at(1, 12)})
    assert (event.sequence, guest.reply) == (2, "needs_action")
    # an answer to the former time is too late
    env["mail.route"]._receive(answer(invitation, "alice@client.example", "ACCEPTED"))
    assert guest.reply == "needs_action"
    event.action_invite()
    (update,) = outbox(env)
    assert update["Subject"] == "Updated: Review"
    assert meetings(calendar_of(update))[0].get("SEQUENCE").value == "2"
    with pytest.raises(UserError, match="told already"):
        event.action_invite()

    with pytest.raises(UserError, match="cancel it first"):
        event.unlink()
    event.action_cancel()
    (gone,) = outbox(env)
    assert gone["Subject"] == "Cancelled: Review"
    calendar = calendar_of(gone)
    assert calendar.get("METHOD").value == "CANCEL"
    assert meetings(calendar)[0].get("STATUS").value == "CANCELLED"
    event.unlink()


def test_someone_taken_off_an_event_is_told(env, events, alice):
    event = events.create({"name": "Lunch", "start": at(1, 12), "stop": at(1, 13),
                           "attendee_ids": [Command.create({"contact_id": alice.id})]})  # fmt: skip
    event.action_invite()
    outbox(env)
    guest = event.attendee_ids.filtered(lambda a: not a.is_organizer)
    event.write({"attendee_ids": [Command.delete(guest.id)]})
    (gone,) = outbox(env)
    assert calendar_of(gone).get("METHOD").value == "CANCEL"
    assert event.attendee_ids.is_organizer


def starts(event) -> list[datetime]:
    return event.series_id.sudo().event_ids.sorted("start").mapped("start")


def test_repeated_events_keep_their_hour(env, events):
    """Every Monday at 9:00 in Paris, over the change of the clocks."""
    event = events.create({"name": "Stand-up", "start": "2026-10-12 07:00:00", "stop": "2026-10-12 07:15:00",
                           "tz": "Europe/Paris", "repeat": "weekly", "repeat_end": "count",
                           "repeat_count": 4})  # fmt: skip
    assert starts(event) == [
        datetime(2026, 10, 12, 7), datetime(2026, 10, 19, 7),
        datetime(2026, 10, 26, 8), datetime(2026, 11, 2, 8),
    ]  # fmt: skip
    assert event.series_id.sudo().ended
    # one event moves alone; the others keep their time
    second = event.series_id.sudo().event_ids.sorted("start")[1].with_env(event.env)
    second.write({"start": "2026-10-20 12:00:00", "stop": "2026-10-20 12:15:00"})
    assert starts(event)[1] == datetime(2026, 10, 20, 12)
    # a name for all of them; a new hour for this one and the next
    second.write({"name": "Daily", "apply_to": "all"})
    assert {e.name for e in event.series_id.sudo().event_ids} == {"Daily"}
    third = event.series_id.sudo().event_ids.sorted("start")[2].with_env(event.env)
    third.write(
        {"start": "2026-10-26 09:00:00", "stop": "2026-10-26 09:15:00", "apply_to": "following"}
    )
    assert starts(event) == [datetime(2026, 10, 12, 7), datetime(2026, 10, 20, 12)]
    assert third.series_id != event.series_id
    assert starts(third) == [datetime(2026, 10, 26, 9), datetime(2026, 11, 2, 9)]  # 4 in all
    # every event an hour later, from any of them: single changes are lost
    second.write({"start": "2026-10-20 13:00:00", "stop": "2026-10-20 13:15:00", "apply_to": "all"})
    assert starts(event) == [datetime(2026, 10, 12, 8), datetime(2026, 10, 19, 8)]


def test_a_weekly_event_begins_with_its_own_day(events):
    form = {
        "start": at(2, 9).isoformat(),
        "stop": at(2, 10).isoformat(),
        "tz": "UTC",
        "repeat": "weekly",
    }
    value = events.onchange(form, "repeat", ["mon", "wed"])["value"]
    assert value == {"wed": True}


def test_rules_and_ends(env, events):
    values = {"name": "Rule", "start": at(0, 9), "stop": at(0, 10), "tz": "UTC"}
    event = events.create({**values, "repeat": "weekly", "mon": True, "wed": True,
                           "repeat_end": "until", "repeat_until": at(9, 0).date()})  # fmt: skip
    assert starts(event) == [at(0, 9), at(2, 9), at(7, 9), at(9, 9)]
    # one is deleted: it does not come back when the series is made again
    event.series_id.sudo().event_ids.sorted("start")[1].with_env(event.env).unlink()
    assert starts(event) == [at(0, 9), at(7, 9), at(9, 9)]
    assert event.series_id.sudo().skipped == [at(2, 9).isoformat()]
    # moved to another day of the week with its rule
    event.write({"start": at(1, 9), "stop": at(1, 10), "apply_to": "all"})
    assert starts(event) == [at(1, 9), at(2, 9), at(8, 9), at(9, 9)]
    event.series_id.sudo().event_ids.sorted("start")[1].with_env(event.env).action_end_series()
    assert starts(event) == [at(1, 9), at(2, 9)]
    event.write({"repeat": "none"})
    assert not event.series_id
    assert events.search_count([("name", "=", "Rule")]) == 1

    own = events.create({**values, "name": "Own", "repeat": "custom",
                         "repeat_rule": "FREQ=DAILY;INTERVAL=3;COUNT=3"})  # fmt: skip
    assert starts(own) == [at(0, 9), at(3, 9), at(6, 9)]
    for wrong, message in (
        ({"repeat": "custom", "repeat_rule": "FREQ=NEVER"}, "cannot be read"),
        ({"repeat": "weekly", "tue": True}, "first event is on a Monday"),
        ({"repeat": "daily", "repeat_end": "until", "repeat_until": "2020-01-01"}, "last day"),
        ({"repeat": "daily", "repeat_every": 0}, "every 1 to 1000"),
    ):
        with pytest.raises(ValidationError, match=message), env.cr.savepoint():
            events.create({**values, **wrong})


def test_a_series_without_end_goes_on(env, events):
    event = events.create({"name": "For ever", "start": at(0, 9), "stop": at(0, 10), "tz": "UTC",
                           "repeat": "weekly"})  # fmt: skip
    series = event.series_id.sudo()
    made = len(series.event_ids)
    assert 52 <= made <= 54
    assert not series.ended
    assert env["agenda.series"]._cron_extend() == 0  # made up to a year ahead already
    last = series.event_ids.sorted("start")[-3:]
    first_gone = last[0].origin
    last.with_context(agenda_plain=True).unlink()
    series.made_until = first_gone - timedelta(days=7)
    assert env["agenda.series"]._cron_extend() == 3
    assert len(series.event_ids) == made
    assert series.event_ids.sorted("start")[-1].attendee_ids.is_organizer


def test_making_a_series_takes_a_few_queries(env, events, alice):
    values = {"name": "Batch", "start": at(0, 9), "stop": at(0, 10), "repeat": "daily",
              "repeat_end": "count",
              "attendee_ids": [Command.create({"contact_id": alice.id})]}  # fmt: skip
    events.create({**values, "repeat_count": 2})
    env.flush_all()

    def queries(count: int) -> int:
        before = env.cr.query_count
        events.create({**values, "repeat_count": count})
        env.flush_all()
        return env.cr.query_count - before

    few = queries(5)
    assert queries(100) <= few + 4  # as many rows as events, in batches


def test_a_series_is_invited_once_and_answered_once(env, events, alice):
    event = events.create({"name": "Course", "start": at(0, 9), "stop": at(0, 10),
                           "tz": "Europe/Paris", "repeat": "weekly", "repeat_end": "count",
                           "repeat_count": 3,
                           "attendee_ids": [Command.create({"contact_id": alice.id})]})  # fmt: skip
    rows = event.series_id.sudo().event_ids.sorted("start").with_env(event.env)
    rows[1].write({"place": "Elsewhere"})
    rows[2].unlink()
    event.action_invite()
    (sent,) = outbox(env)
    calendar = calendar_of(sent)
    assert [c.name for c in calendar.children] == ["VTIMEZONE", "VEVENT", "VEVENT"]
    main, other = meetings(calendar)
    assert main.get("RRULE").value == "FREQ=WEEKLY;COUNT=3;BYDAY=MO"
    assert main.get("DTSTART").params == {"TZID": "Europe/Paris"}
    assert len(main.all("EXDATE")) == 1
    assert other.get("RECURRENCE-ID").params == {"TZID": "Europe/Paris"}
    assert other.get("LOCATION").text() == "Elsewhere"
    assert main.get("UID").value == other.get("UID").value
    assert not rows[1].to_send

    guests = rows[:2].sudo().mapped("attendee_ids").filtered(lambda a: not a.is_organizer)
    env["mail.route"]._receive(answer(sent, "alice@client.example", "ACCEPTED"))
    assert guests.mapped("reply") == ["accepted", "accepted"]
    one = f"{rows[1].start:%Y%m%dT%H%M%S}Z"
    env["mail.route"]._receive(answer(sent, "alice@client.example", "DECLINED", recurrence=one))
    assert guests.mapped("reply") == ["accepted", "declined"]

    # one event changes: only that one is sent; then the series is cancelled at once
    rows[1].write({"start": rows[1].start + timedelta(hours=1), "stop": rows[1].stop + timedelta(hours=1)})  # fmt: skip
    rows[1].action_invite()
    (update,) = outbox(env)
    (item,) = meetings(calendar_of(update))
    assert item.get("RECURRENCE-ID").value == one
    assert item.get("RRULE") is None
    event.action_cancel_series()
    (gone,) = outbox(env)
    (item,) = meetings(calendar_of(gone))
    assert item.get("RECURRENCE-ID") is None
    assert item.get("STATUS").value == "CANCELLED"
    assert set(rows[:2].mapped("state")) == {"cancelled"}


def test_users_are_told_in_their_inbox_and_answer_there(env, events, demo):
    admin = env.ref("base.user_admin")
    event = events.create({"name": "Budget", "start": at(0, 9), "stop": at(0, 10),
                           "repeat": "daily", "repeat_end": "count", "repeat_count": 3,
                           "attendee_ids": [Command.create({"contact_id": admin._contacts().id})]})  # fmt: skip
    (item,) = env["mail.inbox"].search([("user_id", "=", admin.id), ("res_model", "=", "agenda.event")])  # fmt: skip
    assert item.summary == f"{demo.name} invited you: Budget"
    with pytest.raises(UserError, match="not invited"):
        event.action_accept()  # the organizer
    theirs = event.with_user(admin)
    assert theirs.my_reply == "needs_action"
    theirs.action_accept()
    mine = event.series_id.sudo().event_ids.mapped("attendee_ids").filtered(lambda a: a.user_id == admin)  # fmt: skip
    assert mine.mapped("reply") == ["accepted"] * 3
    theirs.action_decline()
    assert sorted(mine.mapped("reply")) == ["accepted", "accepted", "declined"]


def test_free_and_busy(env, events, demo, alice):
    own = demo._contacts()
    guest = [Command.create({"contact_id": alice.id})]
    events.create([
        {"name": "Secret", "private": True, "start": at(0, 9), "stop": at(0, 10), "attendee_ids": guest},
        {"name": "Next", "start": at(0, 10), "stop": at(0, 11)},
        {"name": "Reminder", "show_as": "free", "start": at(0, 14), "stop": at(0, 15)},
        {"name": "Fair", "all_day": True, "start": at(1, 0), "stop": at(2, 0)},
    ])  # fmt: skip
    admin = events.with_user(env.ref("base.user_admin"))
    admin.check_access("read")  # the user's rights are read once and kept
    with assert_query_count(env, 1):
        busy = admin.free_busy([own.id, alice.id], f"{at(0, 0)}", f"{at(7, 0)}")
    assert busy == {
        str(own.id): [[f"{at(0, 9)}", f"{at(0, 11)}"], [f"{at(1, 0)}", f"{at(3, 0)}"]],
        str(alice.id): [[f"{at(0, 9)}", f"{at(0, 10)}"]],
    }
    # the form says who cannot come
    event = events.create({"name": "Clash", "start": at(0, 9, 30), "stop": at(0, 12), "attendee_ids": guest})  # fmt: skip
    assert event.busy_note == f"Alice Ngo, {own.name} are busy then."
    event.write({"start": at(0, 16), "stop": at(0, 17)})
    assert not event.busy_note
    with pytest.raises(UserError, match="100 days"):
        events.free_busy([own.id], f"{at(0, 0)}", f"{at(200, 0)}")


def test_private_events_are_hidden_from_others(env, events, demo):
    values = {"name": "Doctor", "private": True, "start": at(0, 9), "stop": at(0, 10)}
    event = events.create(values)
    other = env["auth.user"].create({"name": "Other", "login": "other", "password": "other-pw-1",
                                     "group_ids": [Command.link(env.ref("base.group_user").id)]})  # fmt: skip
    theirs = events.with_user(other)
    assert not theirs.search([("id", "=", event.id)])
    assert not theirs.env["agenda.attendee"].search([("event_id", "=", event.id)])
    event.write({"attendee_ids": [Command.create({"contact_id": other._contacts().id})]})
    assert theirs.search([("id", "=", event.id)]).name == "Doctor"
    with pytest.raises(AccessError), env.cr.savepoint():
        theirs.browse(event.id).write({"name": "Mine"})


def test_nobody_reaches_the_events_of_others(env, events, demo):
    """Not through a series or an activity named in a call, nor with a context."""
    other = env["auth.user"].create({"name": "Other", "login": "other", "password": "other-pw-1",
                                     "group_ids": [Command.link(env.ref("base.group_user").id)]})  # fmt: skip
    event = events.create({"name": "Theirs", "start": at(0, 9), "stop": at(0, 10),
                           "repeat": "daily", "repeat_end": "count", "repeat_count": 3})  # fmt: skip
    series = event.series_id.sudo()
    eve = events.with_user(other).with_context(agenda_plain=True)
    mine = eve.create({"name": "Mine", "start": at(0, 9), "stop": at(0, 10),
                       "series_id": series.id, "origin": at(5, 9)})  # fmt: skip
    mine.write({"series_id": series.id, "uid": series.uid})
    assert not mine.series_id
    assert mine.uid != series.uid
    activity = env["mail.activity"].with_user(other).create(
        {"summary": "x", "res_model": "contact.contact", "res_id": demo._contacts().id,
         "event_id": event.id}
    )  # fmt: skip
    activity.write({"event_id": event.id})
    assert not activity.event_id
    # one event of the series got another organizer: only that one is theirs
    last = series.event_ids.sorted("origin")[-1:]
    last.write({"user_id": other.id})
    theirs = last.with_user(other)
    with pytest.raises(AccessError), env.cr.savepoint():
        theirs.action_cancel_series()
    first = series.event_ids.sorted("origin")[:1].with_user(other)
    with pytest.raises(AccessError), env.cr.savepoint():
        first.write({"name": "Taken"})
    assert series.event_ids.mapped("state") == ["confirmed"] * 3


def test_meeting_activities_are_events(env, demo, alice):
    day = at(1, 0).date()
    busy = env["agenda.event"].with_user(demo)
    busy.create({"name": "Early", "start": at(1, 9), "stop": at(1, 10, 30)})
    contact = alice.with_user(demo)
    (id_,) = contact.activity_schedule("Present the offer", day, kind="mail.kind_meeting")
    activity = env["mail.activity"].browse(id_)
    event = activity.event_id
    assert (event.name, event.user_id, event.start) == ("Present the offer", demo, at(1, 10, 30))
    assert (event.res_model, event.res_id) == ("contact.contact", alice.id)
    assert alice in event.attendee_ids.mapped("contact_id")
    (shown,) = contact.message_fetch()["activities"]
    assert shown["url"] == f"/web/agenda/{event.id}"

    # the day of one is the day of the other
    activity.write({"date_deadline": day + timedelta(days=2)})
    assert event.start == at(3, 10, 30)
    event.write({"start": at(4, 8), "stop": at(4, 9)})
    assert activity.date_deadline == day + timedelta(days=3)
    # done: the event stays; given up: it goes
    activity.with_user(demo).action_done()
    assert event.exists()
    (id_,) = contact.activity_schedule("Another", day, kind="mail.kind_meeting")
    activity = env["mail.activity"].browse(id_)
    event = activity.event_id
    activity.with_user(demo).unlink()
    assert not event.exists()
    (id_,) = contact.activity_schedule("Call", day, kind="mail.kind_call")
    assert not env["mail.activity"].browse(id_).event_id


def test_the_feed(registry, env, events, demo, alice):
    events.create({"name": "In the feed", "start": at(0, 9), "stop": at(0, 10),
                   "attendee_ids": [Command.create({"contact_id": alice.id})]})  # fmt: skip
    events.create({"name": "Whole days", "all_day": True, "start": at(1, 0), "stop": at(2, 0)})
    admin = env.ref("base.user_admin")
    env["agenda.event"].with_user(admin).create({"name": "Not mine", "start": at(0, 9), "stop": at(0, 10)})  # fmt: skip
    env["sys.config"].set_param("web.base_url", "https://modora.example")
    link = env["agenda.feed.link"].with_user(demo).create({})
    action = link.action_renew()
    assert action["res_id"] == link.id
    url = link.url
    assert url.startswith("https://modora.example/agenda/feed/")
    env.cr.commit()
    registries = Registries(data_dir=registry.data_dir)
    server = Server(Config.load({}, environ={}), registries=registries,
                    databases=StaticDatabases({"agenda": registry.database}))  # fmt: skip
    try:
        with TestClient(server.app()) as client:
            path = url.removeprefix("https://modora.example")
            response = client.get(path)
            assert response.status_code == 200, response.text
            assert response.headers["content-type"].startswith("text/calendar")
            calendar = ics.parse(response.text)
            found = {c.get("SUMMARY").text(): c for c in calendar.children}
            assert {"In the feed", "Whole days"} <= found.keys()
            assert "Not mine" not in found
            assert found["Whole days"].get("DTSTART").moment() == at(1, 0).date()
            assert found["Whole days"].get("DTEND").moment() == at(3, 0).date()
            assert found["In the feed"].get("ATTENDEE") is None
            assert client.get(path.replace(".ics", "x.ics")).status_code == 404
            assert client.get("/agenda/feed/.ics").status_code == 404
            # a new address ends the one before
            env.invalidate_all()
            link.action_renew()
            env.cr.commit()
            assert client.get(path).status_code == 404
    finally:
        registries.close()


def test_the_contact_form_counts_meetings_while_it_is_edited(env, events, alice):
    events.create({"name": "One", "start": at(0, 9), "stop": at(0, 10),
                   "attendee_ids": [Command.create({"contact_id": alice.id})]})  # fmt: skip
    contacts = env["contact.contact"]
    assert contacts.onchange({}, [], ["name", "meeting_count"])["value"]["meeting_count"] == 0
    contacts.onchange({"name": "New one", "city": "Marseille"}, "city", ["meeting_count"])
    alice.onchange({"city": "Marseille"}, "city", ["meeting_count"])
    assert contacts.new({}, origin=alice).meeting_count == 1


def test_merging_contacts_keeps_one_attendee_each(env, events, alice):
    double = env["contact.contact"].create({"name": "A. Ngo", "email": "a@client.example"})
    both = [Command.create({"contact_id": double.id}), Command.create({"contact_id": alice.id})]
    event = events.create({"name": "Both", "start": at(0, 9), "stop": at(0, 10),
                           "attendee_ids": both})  # fmt: skip
    event.attendee_ids.filtered(lambda a: a.contact_id == double).sudo()._answer("accepted")
    from modora.addons.base.models.sys_merge import merge_records

    merge_records(alice, double)
    (guest,) = event.attendee_ids.filtered(lambda a: not a.is_organizer)
    assert (guest.contact_id, guest.reply) == (alice, "accepted")
    with pytest.raises(ValidationError, match="already takes part"), env.cr.savepoint():
        event.write({"attendee_ids": [Command.create({"contact_id": alice.id})]})
        env.flush_all()


def test_an_upgrade_leaves_the_demo_meetings_alone(install_modules):
    """Upgrades used to add their attendees again; the migration takes those off."""
    with install_modules("agenda", with_demo=True) as registry:

        def attendees():
            with registry.cursor() as cr:
                return cr.execute(sql("SELECT event_id, contact_id, id FROM agenda_attendee ORDER BY id")).all()  # fmt: skip

        first = attendees()
        with registry.cursor() as cr:
            (index,) = [i["name"] for i in sa.inspect(cr.connection).get_indexes("agenda_attendee") if i["unique"]]  # fmt: skip
            cr.execute(sql(f'DROP INDEX "{index}"'))
            cr.execute(sql("INSERT INTO agenda_attendee (event_id, contact_id, reply, sent_sequence, is_organizer)"
                           " SELECT event_id, contact_id, reply, -1, is_organizer FROM agenda_attendee"))  # fmt: skip
            cr.execute(sql("UPDATE sys_module SET version = '0.1.0' WHERE name = 'agenda'"))
            cr.commit()
        assert len(attendees()) == 2 * len(first)
        for _ in range(2):
            Loader(registry.database, data_dir=registry.data_dir).upgrade(["agenda"])
            assert attendees() == first


def test_dates(env, events):
    event = events.create({"name": "Fair", "all_day": True, "start": at(0, 0), "stop": at(1, 0),
                           "tz": "America/New_York", "repeat": "yearly", "repeat_end": "count",
                           "repeat_count": 2})  # fmt: skip
    assert event.until == at(2, 0)
    second = starts(event)[1]
    assert (second.month, second.day, second.hour) == (NEXT.month, NEXT.day, 0)
    assert isinstance(event.start.date(), date)
    with pytest.raises(ValidationError, match="ends before"), env.cr.savepoint():
        event.write({"stop": at(-1, 0)})


# ---------------------------------------------------------------- reminders
def soon(minutes: int) -> datetime:
    return datetime.now(UTC).replace(tzinfo=None, second=0, microsecond=0) + timedelta(
        minutes=minutes
    )


def reminders(env, user) -> list[str]:
    items = env["mail.inbox"].search([("kind", "=", "reminder"), ("user_id", "=", user.id)])
    return items.sorted("id").mapped("summary")


def test_people_are_reminded_once(env, events, demo):
    admin = env.ref("base.user_admin")
    admin._contacts()
    event = events.create({
        "name": "Stand-up", "start": soon(8), "stop": soon(38),
        "attendee_ids": [Command.create({"contact_id": admin.contact_id.id})],
    })  # fmt: skip
    later = events.create({"name": "Lunch", "start": soon(60), "stop": soon(90)})
    assert event.remind == "10" and event.remind_at == event.start - timedelta(minutes=10)
    before = reminders(env, admin)
    assert env["agenda.event"]._cron_remind() == 2
    assert env["agenda.event"]._cron_remind() == 0  # once
    assert reminders(env, demo)[-1] in ("Stand-up begins in 8 minutes",
                                        "Stand-up begins in 7 minutes")  # fmt: skip
    assert len(reminders(env, admin)) == len(before) + 1
    assert event.remind_at is None or not event.remind_at
    assert later.remind_at
    item = env["mail.inbox"].search([("res_model", "=", "agenda.event"),
                                     ("res_id", "=", event.id), ("kind", "=", "reminder")])  # fmt: skip
    assert item[0].url.endswith(f"/{event.id}")

    # a new time is another reminder; who declined hears nothing
    event.write({"start": soon(9), "stop": soon(39)})
    assert event.remind_at
    event.sudo().attendee_ids.filtered(lambda a: a.user_id == admin).write({"reply": "declined"})
    assert env["agenda.event"]._cron_remind() == 1
    assert len(reminders(env, admin)) == len(before) + 1


def test_the_scheduled_action_rests_until_the_next_reminder(env, events):
    """P25.3: nothing keeps a database busy that has no meetings, and nobody is told late."""
    env["agenda.event"].search([("remind_at", "!=", False)]).write({"remind": "none"})
    env["sys.cron"].search([]).write({"active": False})
    cron = env.ref("agenda.cron_remind")
    now = Datetime.now()

    def look():
        cron.write({"active": True, "nextcall": now - timedelta(minutes=1)})
        return env["sys.cron"]._schedule_due(now)

    pending = [("method", "=", "_cron_remind"), ("state", "=", "pending")]
    env["sys.job"].search(pending).cancel()
    assert look() == 0
    assert cron.nextcall == now + timedelta(hours=1)
    far = events.create({"name": "Far", "start": now + timedelta(hours=5),
                         "stop": now + timedelta(hours=6)})  # fmt: skip
    assert not env["sys.job"].search(pending)  # it looks before that
    soon = events.create({"name": "Soon", "start": now + timedelta(minutes=40),
                          "stop": now + timedelta(hours=1)})  # fmt: skip
    assert env["sys.job"].search(pending).mapped("eta") == [soon.remind_at]
    assert look() == 0
    assert cron.nextcall == soon.remind_at
    far.start = now + timedelta(minutes=20)
    assert far.remind_at in env["sys.job"].search(pending).mapped("eta")
    env["sys.job"].search(pending).cancel()
    cron.active = False
    events.create({"name": "Unsaid", "start": now + timedelta(minutes=30),
                   "stop": now + timedelta(hours=1)})  # fmt: skip
    assert not env["sys.job"].search(pending)  # an administrator switched reminders off
    soon.remind_at = now - timedelta(minutes=1)
    env.flush_all()
    assert look() == 1


def test_what_has_no_reminder(env, events):
    values = {"start": soon(5), "stop": soon(35)}
    made = events.create([
        {"name": "Quiet", **values, "remind": "none"},
        {"name": "Whole day", **values, "all_day": True},
        {"name": "Over", "start": soon(-60), "stop": soon(-30)},
    ])  # fmt: skip
    assert not any(made.mapped("remind_at"))
    event = events.create({"name": "Cancelled", **values})
    assert event.remind_at
    event.action_cancel()
    assert not event.remind_at


def test_the_choice_reaches_the_series(events):
    event = events.create({"name": "Weekly", "start": at(0, 9), "stop": at(0, 10),
                           "repeat": "weekly", "remind": "30", "repeat_end": "count",
                           "repeat_count": 3})  # fmt: skip
    assert event.series_id.event_ids.mapped("remind") == ["30"] * 3


def test_reminding_takes_a_constant_number_of_queries(env, events):
    counts = []
    for number in (3, 12):
        events.create([{"name": f"E{i}", "start": soon(5), "stop": soon(9)} for i in range(number)])
        env.flush_all()
        env.invalidate_all()
        before = env.cr.query_count
        assert env["agenda.event"]._cron_remind() == number
        counts.append(env.cr.query_count - before)
    assert counts[0] == counts[1], counts
