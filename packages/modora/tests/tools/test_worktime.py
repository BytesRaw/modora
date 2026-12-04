# SPDX-License-Identifier: Apache-2.0
"""P11.15: business-time arithmetic, checked against cases computed by hand.

The schedule is a Berlin office, Monday to Friday 08:00-12:00 and 13:00-17:00 local time.
Berlin is UTC+1 in winter (CET) and UTC+2 in summer (CEST); the clocks change on Sunday
2026-03-29 (spring forward) and Sunday 2026-10-25 (fall back). Times are naive UTC.
"""

from __future__ import annotations

from datetime import date, datetime

import pytest

from modora.tools.worktime import WorkWeek

OFFICE = {day: [(8, 12), (13, 17)] for day in range(5)}
EASTER = [(date(2026, 4, 3), date(2026, 4, 3)), (date(2026, 4, 6), date(2026, 4, 6))]


@pytest.fixture
def berlin() -> WorkWeek:
    return WorkWeek(OFFICE, "Europe/Berlin", EASTER)


def utc(*parts: int) -> datetime:
    return datetime(*parts)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("start", "hours", "end", "case"),
    [
        (utc(2026, 3, 23, 7), 3, utc(2026, 3, 23, 10), "Mon 08:00 CET + 3 h = 11:00"),
        (utc(2026, 3, 23, 9), 3, utc(2026, 3, 23, 13), "10:00 + 3 h over lunch = 14:00"),
        (utc(2026, 3, 23, 7), 8, utc(2026, 3, 23, 16), "a full day ends at 17:00"),
        (utc(2026, 3, 23, 7), 1.5, utc(2026, 3, 23, 8, 30), "08:00 + 1.5 h = 09:30"),
        (utc(2026, 3, 23, 11, 30), 0.5, utc(2026, 3, 23, 12, 30), "12:30 (lunch) + 30 min = 13:30"),
        (utc(2026, 3, 21, 10), 1, utc(2026, 3, 23, 8), "from Saturday: Mon 09:00 CET"),
        (utc(2026, 3, 23, 5), 1, utc(2026, 3, 23, 8), "before opening: from 08:00"),
        (utc(2026, 3, 27, 15), 2, utc(2026, 3, 30, 7), "Fri 16:00 CET + 2 h = Mon 09:00 CEST"),
        (utc(2026, 4, 2, 14), 2, utc(2026, 4, 7, 7), "Thu 16:00 + 2 h, Easter: Tue 09:00"),
        (utc(2026, 10, 23, 14), 2, utc(2026, 10, 26, 8), "Fri 16:00 CEST + 2 h = Mon 09:00 CET"),
        (utc(2026, 3, 23, 7), 40, utc(2026, 3, 27, 16), "a week of 40 h ends Friday 17:00"),
        (utc(2026, 3, 26, 7), 16, utc(2026, 3, 27, 16), "Thu 08:00 + 16 h = Fri 17:00 CET"),
        (utc(2026, 3, 22, 12), 0, utc(2026, 3, 22, 12), "no hours: the start"),
    ],
)
def test_add_hours(berlin, start, hours, end, case):
    assert berlin.add_hours(start, hours) == end, case


@pytest.mark.parametrize(
    ("start", "end", "hours", "case"),
    [
        (utc(2026, 3, 23, 7), utc(2026, 3, 23, 16), 8, "Monday 08:00-17:00"),
        (utc(2026, 3, 27, 15), utc(2026, 3, 30, 7), 2, "Fri 16:00 CET to Mon 09:00 CEST"),
        (utc(2026, 3, 30, 7), utc(2026, 3, 27, 15), -2, "backwards"),
        (utc(2026, 3, 30, 6), utc(2026, 4, 13, 6), 64, "two weeks with Easter: 80 - 16 h"),
        (utc(2026, 10, 19, 0), utc(2026, 10, 31, 0), 80, "two weeks across the fall back"),
        (utc(2026, 3, 28, 0), utc(2026, 3, 29, 23), 0, "a weekend"),
    ],
)
def test_hours_between(berlin, start, end, hours, case):
    assert berlin.hours_between(start, end) == hours, case


def test_dst_days_have_23_and_25_hours():
    always = WorkWeek({day: [(0, 24)] for day in range(7)}, "Europe/Berlin")
    # local midnight to local midnight, in UTC
    assert always.hours_between(utc(2026, 3, 28, 23), utc(2026, 3, 29, 22)) == 23
    assert always.hours_between(utc(2026, 10, 24, 22), utc(2026, 10, 25, 23)) == 25
    # 02:30 local does not exist on 2026-03-29: one hour after 01:30 CET is 03:30 CEST
    assert always.add_hours(utc(2026, 3, 29, 0, 30), 1) == utc(2026, 3, 29, 1, 30)


def test_new_york_and_utc():
    new_york = WorkWeek({day: [(9, 17)] for day in range(5)}, "America/New_York")
    # Fri 2026-03-06 16:00 EST (21:00 UTC) + 2 h: the clocks change on Sunday 2026-03-08
    assert new_york.add_hours(utc(2026, 3, 6, 21), 2) == utc(2026, 3, 9, 14)  # Mon 10:00 EDT
    plain = WorkWeek({day: [(9, 17)] for day in range(5)})
    assert plain.add_hours(utc(2026, 3, 6, 16), 2) == utc(2026, 3, 9, 10)
    assert plain.weekly_hours == 40


def test_overlapping_spans_and_checks():
    week = WorkWeek({0: [(8, 12), (10, 14)]}, "UTC")
    assert week.weekly_hours == 6
    assert week.hours_between(utc(2026, 3, 23), utc(2026, 3, 24)) == 6
    assert week.is_working(utc(2026, 3, 23, 13)) and not week.is_working(utc(2026, 3, 23, 14))
    with pytest.raises(ValueError, match="within 0-24"):
        WorkWeek({0: [(17, 8)]})
    with pytest.raises(ValueError, match="positive"):
        week.add_hours(utc(2026, 3, 23), -1)
    with pytest.raises(ValueError, match="no working hours"):
        WorkWeek({}).add_hours(utc(2026, 3, 23), 1)
