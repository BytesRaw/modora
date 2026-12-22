# SPDX-License-Identifier: Apache-2.0
# pyright: reportOptionalMemberAccess=false
"""Calendar files (P13.10)."""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from modora.tools import ics


def test_what_is_written_is_read_back():
    calendar = ics.calendar("REQUEST")
    event = ics.Component("VEVENT")
    calendar.children.append(event)
    text = "Lunch; soup, bread \\ water\nüñí " + "é" * 100
    event.text("SUMMARY", text)
    event.text("LOCATION", "")
    event.add("ATTENDEE", "mailto:a@b.example", cn='Smith, "Al"; X\r\nBEGIN:VEVENT', rsvp="TRUE")
    event.moment("DTSTART", datetime(2026, 7, 1, 9), ZoneInfo("Europe/Paris"))
    event.moment("DTEND", datetime(2026, 7, 1, 8))
    event.moment("DTSTAMP", date(2026, 7, 1))
    written = str(calendar)
    assert all(len(line.encode()) <= 75 for line in written.split("\r\n"))
    assert written.count("BEGIN:VEVENT\r\n") == 1  # nothing is smuggled in through a name

    read = ics.parse(written)
    assert read.get("METHOD").value == "REQUEST"
    (back,) = read.children
    assert back.get("SUMMARY").text() == text
    assert back.get("LOCATION") is None
    attendee = back.get("ATTENDEE")
    assert attendee.value == "mailto:a@b.example"
    assert attendee.params == {"CN": "Smith, 'Al'; X  BEGIN:VEVENT", "RSVP": "TRUE"}
    assert back.get("DTSTART").moment() == datetime(2026, 7, 1, 7, tzinfo=UTC)
    assert back.get("DTEND").moment() == datetime(2026, 7, 1, 8, tzinfo=UTC)
    assert back.get("DTSTAMP").moment() == date(2026, 7, 1)


def test_reading_files_of_others():
    read = ics.parse(
        "\ufeffBEGIN:VCALENDAR\nMETHOD:REPLY\nnonsense\nBEGIN:VEVENT\nUID:1\n"
        'ATTENDEE;PARTSTAT=ACCEPTED;CN="A: B":MAILTO:X@\n Y.example\n'
        "DTSTART;TZID=Nowhere/Zone:20260101T090000\nEND:VEVENT\nEND:VCALENDAR"
    )
    event = read.children[0]
    assert event.get("ATTENDEE").value == "MAILTO:X@Y.example"
    assert event.get("ATTENDEE").params["CN"] == "A: B"
    assert event.get("DTSTART").moment() == datetime(2026, 1, 1, 9)
    for text in ("", "hello", "BEGIN:VEVENT\nEND:VEVENT"):
        with pytest.raises(ValueError, match="not a calendar"):
            ics.parse(text)


def test_time_zones_tell_when_the_clocks_change():
    zone = ics.timezone(ZoneInfo("Europe/Paris"), datetime(2026, 3, 1), datetime(2027, 3, 1))
    parts = {
        (p.name, p.get("TZOFFSETFROM").value, p.get("TZOFFSETTO").value): [
            p.get("DTSTART").value, *(r.value for r in p.all("RDATE"))
        ]
        for p in zone.children
    }  # fmt: skip
    assert parts == {
        ("STANDARD", "+0100", "+0100"): ["20260101T010000"],
        ("DAYLIGHT", "+0100", "+0200"): ["20260329T020000", "20270328T020000"],
        ("STANDARD", "+0200", "+0100"): ["20261025T030000", "20271031T030000"],
    }
    assert len(ics.timezone(ZoneInfo("Asia/Riyadh"), datetime(2026, 1, 1), datetime(2030, 1, 1)).children) == 1  # fmt: skip
