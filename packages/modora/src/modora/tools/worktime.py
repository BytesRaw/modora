# SPDX-License-Identifier: Apache-2.0
"""Business-time arithmetic over a weekly working schedule (``org.schedule``, PLAN P11.15).

A :class:`WorkWeek` holds working hours per weekday in a time zone, and holidays. Times given
to and returned by the functions are naive UTC datetimes, as the ORM stores them; working hours
are local wall-clock times, so a daylight-saving change moves them in UTC::

    week = WorkWeek({0: [(8, 12), (13, 17)], ...}, "Europe/Berlin", holidays=[...])
    week.add_hours(datetime(2026, 3, 27, 15), 2)   # Fri 16:00 CET + 2 h → Mon 09:00 CEST
    week.hours_between(a, b)
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

__all__ = ["WorkWeek", "holidays_of"]

MAX_DAYS = 3 * 366
"""How far the arithmetic looks for working time before giving up."""


def _local_time(hours: float) -> tuple[int, time]:
    """``(extra days, wall-clock time)`` of a number of hours after midnight (24 → next day)."""
    minutes = round(hours * 60)
    days, minutes = divmod(minutes, 24 * 60)
    return days, time(minutes // 60, minutes % 60)


@dataclass(frozen=True)
class WorkWeek:
    """Working hours per weekday (Monday = 0) as ``(from, to)`` hours in ``tz``, and holidays
    as inclusive ``(first day, last day)`` pairs of local dates."""

    hours: Mapping[int, Sequence[tuple[float, float]]]
    tz: str = "UTC"
    holidays: Sequence[tuple[date, date]] = ()
    _zone: ZoneInfo = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        try:
            zone = ZoneInfo(self.tz or "UTC")
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown time zone {self.tz!r}") from exc
        object.__setattr__(self, "_zone", zone)
        for weekday, spans in self.hours.items():
            if not 0 <= weekday <= 6:
                raise ValueError(f"weekday {weekday} is not between 0 (Monday) and 6 (Sunday)")
            for start, end in spans:
                if not 0 <= start < end <= 24:
                    raise ValueError(f"working hours {start}-{end} must be within 0-24, in order")

    # ------------------------------------------------------------ intervals
    def _utc(self, day: date, hours: float) -> datetime:
        extra, wall = _local_time(hours)
        local = datetime.combine(day + timedelta(days=extra), wall, tzinfo=self._zone)
        return local.astimezone(UTC).replace(tzinfo=None)

    def _local_date(self, moment: datetime) -> date:
        return moment.replace(tzinfo=UTC).astimezone(self._zone).date()

    def is_holiday(self, day: date) -> bool:
        return any(first <= day <= last for first, last in self.holidays)

    def intervals(self, day: date) -> list[tuple[datetime, datetime]]:
        """The working intervals of a local day, in UTC, merged and in order."""
        if self.is_holiday(day):
            return []
        spans = sorted(self.hours.get(day.weekday(), ()))
        merged: list[list[float]] = []
        for start, end in spans:
            if merged and start <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end])
        result = []
        for start, end in merged:
            first, last = self._utc(day, start), self._utc(day, end)
            if first < last:  # a span inside a skipped hour (spring forward) is empty
                result.append((first, last))
        return result

    def _from(self, moment: datetime) -> Iterator[tuple[datetime, datetime]]:
        day = self._local_date(moment) - timedelta(days=1)
        for offset in range(MAX_DAYS):
            yield from self.intervals(day + timedelta(days=offset))
        raise ValueError(f"no working time within {MAX_DAYS} days of {moment}")

    @property
    def weekly_hours(self) -> float:
        """Working hours of a week without holidays (wall-clock hours)."""
        total = 0.0
        for spans in self.hours.values():
            covered: list[list[float]] = []
            for start, end in sorted(spans):
                if covered and start <= covered[-1][1]:
                    covered[-1][1] = max(covered[-1][1], end)
                else:
                    covered.append([start, end])
            total += sum(end - start for start, end in covered)
        return total

    # ------------------------------------------------------------ arithmetic
    def add_hours(self, start: datetime, hours: float) -> datetime:
        """The moment ``hours`` of working time after ``start`` (naive UTC, to the second).

        Zero hours from outside working time give ``start``; a positive number of hours ends
        inside working time (at the end of an interval when it fills it exactly).
        """
        if hours < 0:
            raise ValueError("add_hours needs a positive number of hours")
        start = _naive(start)
        remaining = timedelta(seconds=round(hours * 3600))
        if not remaining:
            return start
        if not self.weekly_hours:
            raise ValueError("the schedule has no working hours")
        for first, last in self._from(start):
            if last <= start:
                continue
            first = max(first, start)
            available = last - first
            if remaining <= available:
                return first + remaining
            remaining -= available
        raise AssertionError("unreachable")  # pragma: no cover

    def hours_between(self, start: datetime, end: datetime) -> float:
        """Working hours between two moments (negative when ``end`` is before ``start``)."""
        start, end = _naive(start), _naive(end)
        if end < start:
            return -self.hours_between(end, start)
        total = timedelta()
        day = self._local_date(start) - timedelta(days=1)
        last_day = self._local_date(end) + timedelta(days=1)
        while day <= last_day:
            for first, last in self.intervals(day):
                overlap = min(last, end) - max(first, start)
                if overlap > timedelta():
                    total += overlap
            day += timedelta(days=1)
        return total.total_seconds() / 3600

    def is_working(self, moment: datetime) -> bool:
        """Whether ``moment`` (naive UTC) is inside working hours."""
        moment = _naive(moment)
        day = self._local_date(moment)
        return any(first <= moment < last for first, last in self.intervals(day))


def _naive(moment: datetime | date) -> datetime:
    if not isinstance(moment, datetime):
        return datetime(moment.year, moment.month, moment.day)
    if moment.tzinfo is not None:
        moment = moment.astimezone(UTC).replace(tzinfo=None)
    return moment


def holidays_of(rows: Iterable[tuple[date | None, date | None]]) -> list[tuple[date, date]]:
    """Holiday ranges from ``(first, last)`` pairs, a missing last day meaning one day."""
    return [(first, last or first) for first, last in rows if first]
