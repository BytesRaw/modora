# SPDX-License-Identifier: Apache-2.0
"""Recurrence rules (P13.10)."""

from datetime import datetime
from itertools import islice
from zoneinfo import ZoneInfo

import pytest

from modora.tools.rrule import Rule


def days(rule: str, first: str, limit: int = 6) -> list[str]:
    start = datetime.fromisoformat(first)
    return [f"{d:%Y-%m-%d}" for d in islice(Rule.parse(rule).starts(start), limit)]


@pytest.mark.parametrize(
    ("rule", "first", "expected"),
    [
        ("FREQ=DAILY;COUNT=3", "2026-12-30T09:00", ["2026-12-30", "2026-12-31", "2027-01-01"]),
        ("FREQ=DAILY;INTERVAL=2;UNTIL=20260105", "2026-01-01T09:00",
         ["2026-01-01", "2026-01-03", "2026-01-05"]),
        ("FREQ=DAILY;BYDAY=MO,TU,WE,TH,FR;COUNT=4", "2026-01-01T09:00",
         ["2026-01-01", "2026-01-02", "2026-01-05", "2026-01-06"]),
        ("FREQ=WEEKLY;BYDAY=TU,TH;COUNT=5", "2026-01-06T09:00",
         ["2026-01-06", "2026-01-08", "2026-01-13", "2026-01-15", "2026-01-20"]),
        # the week a biweekly rule counts in depends on the day it begins with
        ("FREQ=WEEKLY;INTERVAL=2;COUNT=4;BYDAY=TU,SU;WKST=MO", "1997-08-05T09:00",
         ["1997-08-05", "1997-08-10", "1997-08-19", "1997-08-24"]),
        ("FREQ=WEEKLY;INTERVAL=2;COUNT=4;BYDAY=TU,SU;WKST=SU", "1997-08-05T09:00",
         ["1997-08-05", "1997-08-17", "1997-08-19", "1997-08-31"]),
        ("FREQ=MONTHLY;COUNT=4", "2026-01-31T09:00",  # months without a 31st are left out
         ["2026-01-31", "2026-03-31", "2026-05-31", "2026-07-31"]),
        ("FREQ=MONTHLY;BYMONTHDAY=-1;COUNT=3", "2026-01-31T09:00",
         ["2026-01-31", "2026-02-28", "2026-03-31"]),
        ("FREQ=MONTHLY;BYDAY=-1FR;COUNT=3", "2026-01-30T09:00",
         ["2026-01-30", "2026-02-27", "2026-03-27"]),
        ("FREQ=MONTHLY;BYDAY=2TU;COUNT=3", "2026-01-13T09:00",
         ["2026-01-13", "2026-02-10", "2026-03-10"]),
        ("FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1;COUNT=3", "2026-01-30T09:00",
         ["2026-01-30", "2026-02-27", "2026-03-31"]),
        ("FREQ=MONTHLY;BYDAY=FR;BYMONTHDAY=13;COUNT=3", "2026-02-13T09:00",
         ["2026-02-13", "2026-03-13", "2026-11-13"]),
        ("FREQ=YEARLY;COUNT=2", "2024-02-29T09:00", ["2024-02-29", "2028-02-29"]),
        ("FREQ=YEARLY;BYMONTH=11;BYDAY=4TH;COUNT=3", "2026-11-26T09:00",
         ["2026-11-26", "2027-11-25", "2028-11-23"]),
        ("FREQ=YEARLY;BYDAY=20MO;COUNT=2", "1997-05-19T09:00", ["1997-05-19", "1998-05-18"]),
        ("FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30", "2026-02-01T09:00", ["2026-02-01"]),  # never
    ],
)  # fmt: skip
def test_starts(rule, first, expected):
    assert days(rule, first) == expected


def test_the_rule_is_written_as_it_was_read():
    for text in (
        "FREQ=WEEKLY;INTERVAL=2;COUNT=4;BYDAY=TU,SU;WKST=SU",
        "FREQ=MONTHLY;UNTIL=20270101T080000Z;BYDAY=-1FR",
        "FREQ=YEARLY;BYMONTH=1,6;BYMONTHDAY=1,-1;BYSETPOS=1",
    ):
        assert str(Rule.parse(text)) == text
        assert str(Rule.parse(f"RRULE:{text.lower()}")) == text


def test_until_in_utc_is_compared_in_the_zone_of_the_event():
    rule = Rule.parse("FREQ=DAILY;UNTIL=20260103T080000Z")
    first = datetime(2026, 1, 1, 9)
    assert len(list(rule.starts(first, ZoneInfo("Europe/Paris")))) == 3  # 9:00 is 8:00 UTC
    assert len(list(rule.starts(first))) == 2


@pytest.mark.parametrize(
    "rule",
    ["", "FREQ=HOURLY", "COUNT=3", "FREQ=DAILY;COUNT=0", "FREQ=DAILY;COUNT=2;UNTIL=20260101",
     "FREQ=WEEKLY;BYDAY=2MO", "FREQ=WEEKLY;BYDAY=XX", "FREQ=YEARLY;BYWEEKNO=3", "FREQ=DAILY;UNTIL=x",
     "FREQ=MONTHLY;BYMONTHDAY=0", "FREQ=DAILY;FREQ=DAILY", "FREQ=DAILY;BYSETPOS=1",
     "FREQ=DAILY;INTERVAL=0", "FREQ=WEEKLY;BYMONTHDAY=1"],
)  # fmt: skip
def test_invalid_rules(rule):
    with pytest.raises(ValueError):
        Rule.parse(rule)
