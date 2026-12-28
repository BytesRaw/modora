# SPDX-License-Identifier: Apache-2.0
"""Time zones: datetimes are stored in UTC, days and clock times are those of a person."""

from __future__ import annotations

from datetime import UTC, date, datetime, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

__all__ = ["day_start", "is_day", "to_local", "to_utc", "zone"]


def zone(name: Any) -> ZoneInfo:
    """The time zone called ``name``; UTC when it is empty or unknown."""
    try:
        return ZoneInfo(name or "UTC")
    except (KeyError, ValueError, OSError, TypeError):  # ZoneInfoNotFoundError is a KeyError
        return ZoneInfo("UTC")


def to_local(moment: datetime, tz: ZoneInfo) -> datetime:
    """A stored (UTC) datetime in the time of ``tz``, naive."""
    return _shift(moment, UTC, tz)


def to_utc(moment: datetime, tz: ZoneInfo) -> datetime:
    """A naive time of ``tz`` as it is stored (UTC)."""
    return _shift(moment, tz, UTC)


def _shift(moment: datetime, source: tzinfo, target: tzinfo) -> datetime:
    try:
        return moment.replace(tzinfo=source).astimezone(target).replace(tzinfo=None)
    except OverflowError:  # the first or the last day there is
        return moment


def is_day(value: Any) -> bool:
    """Whether ``value`` is a day without a time: a date, or ``YYYY-MM-DD``."""
    if isinstance(value, str):
        return len(value) == 10
    return isinstance(value, date) and not isinstance(value, datetime)


def day_start(day: date | str, tz: ZoneInfo) -> datetime:
    """When ``day`` begins in ``tz``, as it is stored (UTC)."""
    if isinstance(day, str):
        day = date.fromisoformat(day)
    return to_utc(datetime(day.year, day.month, day.day), tz)
