# SPDX-License-Identifier: Apache-2.0
"""Days and clock times of a time zone, and moments in UTC."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from modora.tools.timezones import day_start, is_day, to_local, to_utc, zone

RIYADH = zone("Asia/Riyadh")


def test_zone():
    assert RIYADH.key == "Asia/Riyadh"
    for unknown in (None, "", "No/Where", "../../etc/passwd", "Asia", 3):
        assert zone(unknown).key == "UTC", unknown


def test_there_and_back():
    moment = datetime(2025, 12, 31, 22, 30, 5)
    local = to_local(moment, RIYADH)
    assert local == datetime(2026, 1, 1, 1, 30, 5) and to_utc(local, RIYADH) == moment
    # the ends of the calendar stay what they are
    assert to_utc(datetime.min, RIYADH) == datetime.min
    assert to_local(datetime.max, RIYADH) == datetime.max


@pytest.mark.parametrize("day", ["2026-01-01", date(2026, 1, 1)])
def test_day_start(day):
    assert is_day(day)
    assert day_start(day, RIYADH) == datetime(2025, 12, 31, 21)
    assert day_start(day, zone("America/New_York")) == datetime(2026, 1, 1, 5)


def test_a_day_that_begins_at_one_o_clock():
    """Clocks in Cairo went from 23:59 to 1:00 on 24 April 2026: the day began at 22:00 UTC."""
    assert day_start("2026-04-24", zone("Africa/Cairo")) == datetime(2026, 4, 23, 22)


def test_moments_are_not_days():
    for value in (datetime(2026, 1, 1), "2026-01-01 00:00:00", "2026-01-01T00:00", None, False, 5):
        assert not is_day(value)
