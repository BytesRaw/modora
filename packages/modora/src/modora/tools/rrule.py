# SPDX-License-Identifier: Apache-2.0
"""Recurrence rules of RFC 5545 (``FREQ=WEEKLY;BYDAY=MO,WE;COUNT=10``) on local datetimes.

A :class:`Rule` gives the starts of a repeating event in the time of its own time zone (naive
datetimes), so "every Monday at 9:00" stays at 9:00 when the clocks change. Supported: ``FREQ``
(daily, weekly, monthly, yearly), ``INTERVAL``, ``COUNT``, ``UNTIL``, ``BYDAY`` (with positions,
``-1FR``), ``BYMONTHDAY`` (from the end too), ``BYMONTH``, ``BYSETPOS`` and ``WKST``; other
parts are refused rather than ignored.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

__all__ = ["WEEKDAYS", "Rule"]

WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
FREQUENCIES = ("DAILY", "WEEKLY", "MONTHLY", "YEARLY")
_BYDAY = re.compile(r"([+-]?\d{1,2})?(MO|TU|WE|TH|FR|SA|SU)")
_LAST_YEAR = 9000
_EMPTY = 1_000
"""Periods without any start (30 February) after which a rule has ended."""


@dataclass(frozen=True)
class Rule:
    """A recurrence rule; :meth:`parse` reads one, ``str()`` writes it."""

    freq: str
    interval: int = 1
    count: int | None = None
    until: datetime | None = None
    """The last moment a start may have: local, or in UTC when it has a time zone."""
    byday: tuple[tuple[int, int], ...] = ()
    """``(position, weekday)``: position 0 is every one of the period, Monday is weekday 0."""
    bymonthday: tuple[int, ...] = ()
    bymonth: tuple[int, ...] = ()
    bysetpos: tuple[int, ...] = ()
    wkst: int = 0

    @classmethod
    def parse(cls, text: str) -> Rule:
        """Read a rule; ``ValueError`` when it is invalid or uses a part not supported."""
        parts: dict[str, str] = {}
        for part in text.strip().removeprefix("RRULE:").strip(";").split(";"):
            key, equals, value = part.partition("=")
            key = key.strip().upper()
            if not equals or not value or key in parts:
                raise ValueError(f"malformed recurrence rule part {part!r}")
            parts[key] = value.strip().upper()
        freq = parts.pop("FREQ", "")
        if freq not in FREQUENCIES:
            raise ValueError(f"FREQ must be one of {', '.join(FREQUENCIES)}")
        byday = []
        for item in filter(None, parts.pop("BYDAY", "").split(",")):
            match = _BYDAY.fullmatch(item)
            if match is None:
                raise ValueError(f"invalid BYDAY {item!r}")
            position = int(match[1] or 0)
            if match[1] and (not position or freq not in ("MONTHLY", "YEARLY")):
                raise ValueError(f"BYDAY {item!r} has no meaning in a {freq.lower()} rule")
            byday.append((position, WEEKDAYS.index(match[2])))
        until = parts.pop("UNTIL", None)
        count = parts.pop("COUNT", None)
        if until and count:
            raise ValueError("a rule has COUNT or UNTIL, not both")
        wkst = parts.pop("WKST", "MO")
        if wkst not in WEEKDAYS:
            raise ValueError(f"invalid WKST {wkst!r}")
        rule = cls(
            freq,
            interval=_number(parts.pop("INTERVAL", "1"), "INTERVAL", 1, 1_000),
            count=_number(count, "COUNT", 1, 100_000) if count else None,
            until=_parse_until(until) if until else None,
            byday=tuple(byday),
            bymonthday=_numbers(parts.pop("BYMONTHDAY", ""), "BYMONTHDAY", 31, negative=True),
            bymonth=_numbers(parts.pop("BYMONTH", ""), "BYMONTH", 12),
            bysetpos=_numbers(parts.pop("BYSETPOS", ""), "BYSETPOS", 366, negative=True),
            wkst=WEEKDAYS.index(wkst),
        )
        if parts:
            raise ValueError(f"recurrence rule part {next(iter(parts))} is not supported")
        if rule.bymonthday and freq == "WEEKLY":
            raise ValueError("BYMONTHDAY has no meaning in a weekly rule")
        if rule.bysetpos and not (rule.byday or rule.bymonthday or rule.bymonth):
            raise ValueError("BYSETPOS needs another BY part")
        return rule

    def __str__(self) -> str:
        parts = [f"FREQ={self.freq}"]
        if self.interval != 1:
            parts.append(f"INTERVAL={self.interval}")
        if self.count:
            parts.append(f"COUNT={self.count}")
        if self.until:
            zulu = "Z" if self.until.tzinfo else ""
            parts.append(f"UNTIL={self.until:%Y%m%dT%H%M%S}{zulu}")
        if self.bymonth:
            parts.append("BYMONTH=" + ",".join(map(str, self.bymonth)))
        if self.bymonthday:
            parts.append("BYMONTHDAY=" + ",".join(map(str, self.bymonthday)))
        if self.byday:
            days = (f"{position or ''}{WEEKDAYS[day]}" for position, day in self.byday)
            parts.append("BYDAY=" + ",".join(days))
        if self.bysetpos:
            parts.append("BYSETPOS=" + ",".join(map(str, self.bysetpos)))
        if self.wkst:
            parts.append(f"WKST={WEEKDAYS[self.wkst]}")
        return ";".join(parts)

    def ending(self, until: datetime) -> Rule:
        """The same rule with no start after ``until``."""
        return replace(self, count=None, until=until)

    def starts(self, first: datetime, tz: ZoneInfo | None = None) -> Iterator[datetime]:
        """The starts of an event that begins at ``first``, in order, without end when the rule
        has none. ``first`` always counts, as calendars do. ``tz`` is the zone ``first`` is in,
        for a rule whose ``UNTIL`` is in UTC."""
        until = self.until
        if until is not None and until.tzinfo is not None:
            until = until.astimezone(tz or UTC).replace(tzinfo=None)
        yield first
        found = 1
        empty = 0
        for days in self._periods(first.date()):
            empty = 0 if days else empty + 1
            if empty > _EMPTY:
                return
            for day in days:
                start = datetime.combine(day, first.time())
                if start <= first:
                    continue
                if (until and start > until) or (self.count and found >= self.count):
                    return
                yield start
                found += 1
            if self.count and found >= self.count:
                return
            if until and days and datetime.combine(days[0], first.time()) > until:
                return

    # ------------------------------------------------------------ the days of each period
    def _periods(self, first: date) -> Iterator[list[date]]:
        """The days of each period (day, week, month or year) from the one of ``first`` on."""
        step = self.interval
        if self.freq == "DAILY":
            day = first
            while day.year < _LAST_YEAR:
                yield [day] if self._keeps(day) else []
                day += timedelta(days=step)
        elif self.freq == "WEEKLY":
            weekdays = {weekday for _, weekday in self.byday} or {first.weekday()}
            monday = first - timedelta(days=(first.weekday() - self.wkst) % 7)
            while monday.year < _LAST_YEAR:
                week = [monday + timedelta(days=i) for i in range(7)]
                yield self._positions(
                    [d for d in week if d.weekday() in weekdays
                     and (not self.bymonth or d.month in self.bymonth)]
                )  # fmt: skip
                monday += timedelta(weeks=step)
        elif self.freq == "MONTHLY":
            index = first.year * 12 + first.month - 1
            while index // 12 < _LAST_YEAR:
                year, month = index // 12, index % 12 + 1
                allowed = not self.bymonth or month in self.bymonth
                yield self._positions(self._in_month(year, month, first)) if allowed else []
                index += step
        else:
            year = first.year
            while year < _LAST_YEAR:
                yield self._positions(self._in_year(year, first))
                year += step

    def _in_month(self, year: int, month: int, first: date) -> list[date]:
        last = calendar.monthrange(year, month)[1]
        days = [date(year, month, day) for day in range(1, last + 1)]
        if not self.byday and not self.bymonthday:
            return [d for d in days if d.day == first.day]
        if self.bymonthday:
            wanted = {n if n > 0 else last + 1 + n for n in self.bymonthday}
            days = [d for d in days if d.day in wanted]
        return _on_weekdays(days, self.byday, date(year, month, 1), date(year, month, last))

    def _in_year(self, year: int, first: date) -> list[date]:
        if self.byday and not self.bymonth and not self.bymonthday:  # positions in the year
            start, end = date(year, 1, 1), date(year, 12, 31)
            days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
            return _on_weekdays(days, self.byday, start, end)
        months = self.bymonth or (range(1, 13) if self.bymonthday else (first.month,))
        return [day for month in sorted(months) for day in self._in_month(year, month, first)]

    def _keeps(self, day: date) -> bool:
        last = calendar.monthrange(day.year, day.month)[1]
        return (
            (not self.bymonth or day.month in self.bymonth)
            and (
                not self.bymonthday
                or day.day in self.bymonthday
                or day.day - last - 1 in self.bymonthday
            )
            and (not self.byday or day.weekday() in {weekday for _, weekday in self.byday})
        )

    def _positions(self, days: list[date]) -> list[date]:
        if not self.bysetpos:
            return days
        size = len(days)
        chosen = {n - 1 if n > 0 else size + n for n in self.bysetpos}
        return [day for i, day in enumerate(days) if i in chosen]


def _on_weekdays(
    days: list[date], byday: tuple[tuple[int, int], ...], start: date, end: date
) -> list[date]:
    """Those of ``days`` on the weekdays of ``byday``, positions counted from ``start`` to
    ``end`` (``-1`` is the last one)."""
    if not byday:
        return days
    return [
        day for day in days
        if any(
            day.weekday() == weekday
            and position in (0, (day - start).days // 7 + 1, -((end - day).days // 7 + 1))
            for position, weekday in byday
        )
    ]  # fmt: skip


def _number(text: str, name: str, low: int, high: int) -> int:
    if not re.fullmatch(r"[+-]?\d{1,6}", text) or not low <= int(text) <= high:
        raise ValueError(f"invalid {name} {text!r}")
    return int(text)


def _numbers(text: str, name: str, high: int, negative: bool = False) -> tuple[int, ...]:
    numbers = [_number(n, name, -high if negative else 1, high) for n in text.split(",") if text]
    if 0 in numbers:
        raise ValueError(f"invalid {name} 0")
    return tuple(numbers)


def _parse_until(text: str) -> datetime:
    try:
        if len(text) == 8:
            return datetime.strptime(text, "%Y%m%d").replace(hour=23, minute=59, second=59)
        if text.endswith("Z"):
            return datetime.strptime(text, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        return datetime.strptime(text, "%Y%m%dT%H%M%S")
    except ValueError:
        raise ValueError(f"invalid UNTIL {text!r}") from None
