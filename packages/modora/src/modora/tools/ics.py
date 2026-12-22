# SPDX-License-Identifier: Apache-2.0
"""Calendar files (iCalendar, RFC 5545): a small writer and reader.

A calendar is a tree of :class:`Component` (``VCALENDAR`` with ``VEVENT`` and ``VTIMEZONE``
inside), each with its properties in order. Text is escaped by :meth:`Component.text`, and long
lines are folded; :func:`parse` undoes both and never fails on properties it does not know.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

__all__ = ["Component", "Property", "calendar", "parse", "timezone"]

PRODUCT = "-//Bytesraw//Modora//EN"
MAX_SIZE = 1_000_000


@dataclass
class Property:
    name: str
    value: str
    """As written in the file: escaped (see :meth:`text`)."""
    params: dict[str, str] = field(default_factory=dict)

    def text(self) -> str:
        """The value of a text property, unescaped."""
        return re.sub(r"\\(.)", lambda m: "\n" if m[1] in "nN" else m[1], self.value)

    def moment(self) -> date | datetime:
        """The value of a date or time property: a ``date``, a datetime in UTC, or a naive
        datetime (floating, or of a zone this system does not know)."""
        value = self.value.strip()
        if len(value) == 8:
            return datetime.strptime(value, "%Y%m%d").date()
        if value.endswith("Z"):
            return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        moment = datetime.strptime(value, "%Y%m%dT%H%M%S")
        try:
            zone = ZoneInfo(self.params["TZID"])
        except (KeyError, ValueError, OSError):
            return moment
        return moment.replace(tzinfo=zone).astimezone(UTC)


@dataclass
class Component:
    name: str
    properties: list[Property] = field(default_factory=list)
    children: list[Component] = field(default_factory=list)

    # ------------------------------------------------------------ writing
    def add(self, name: str, value: str, /, **params: str | None) -> None:
        """Add a property whose value is already in the file's form."""
        kept = {key.replace("_", "-").upper(): v for key, v in params.items() if v is not None}
        self.properties.append(Property(name, value, kept))

    def text(self, name: str, value: str | None) -> None:
        """Add a text property; nothing when it is empty."""
        if value:
            escaped = re.sub(r"([\\;,])", r"\\\1", value.replace("\r\n", "\n"))
            self.add(name, re.sub(r"[\r\n]", r"\\n", escaped))

    def moment(self, name: str, value: date | datetime, tz: ZoneInfo | None = None) -> None:
        """Add a date (``VALUE=DATE``), a local time of ``tz``, or a time in UTC (naive
        datetimes without ``tz`` are taken as UTC, as the ORM stores them)."""
        if not isinstance(value, datetime):
            self.add(name, f"{value:%Y%m%d}", value="DATE")
        elif tz is not None:
            self.add(name, f"{value:%Y%m%dT%H%M%S}", tzid=tz.key)
        else:
            utc = value.astimezone(UTC) if value.tzinfo else value
            self.add(name, f"{utc:%Y%m%dT%H%M%S}Z")

    def __str__(self) -> str:
        return "".join(f"{line}\r\n" for line in self._lines())

    def _lines(self) -> Iterator[str]:
        yield f"BEGIN:{self.name}"
        for prop in self.properties:
            params = "".join(f";{key}={_param(value)}" for key, value in prop.params.items())
            yield from _fold(f"{prop.name}{params}:{prop.value}")
        for child in self.children:
            yield from child._lines()
        yield f"END:{self.name}"

    # ------------------------------------------------------------ reading
    def get(self, name: str) -> Property | None:
        """The first property called ``name``."""
        return next((prop for prop in self.properties if prop.name == name), None)

    def all(self, name: str) -> list[Property]:
        return [prop for prop in self.properties if prop.name == name]


def calendar(method: str | None = None) -> Component:
    """An empty ``VCALENDAR``; ``method`` for those sent by email (``REQUEST``, ``CANCEL``)."""
    result = Component("VCALENDAR")
    result.add("VERSION", "2.0")
    result.add("PRODID", PRODUCT)
    result.add("CALSCALE", "GREGORIAN")
    if method:
        result.add("METHOD", method)
    return result


def _param(value: str) -> str:
    """A parameter value: quoted when it has to be, without what a parameter cannot hold."""
    clean = re.sub(r"[\x00-\x1f\x7f]", " ", value).replace('"', "'")
    return f'"{clean}"' if re.search(r"[:;,]", clean) else clean


def _fold(line: str) -> Iterator[str]:
    """Lines of at most 75 octets, those after the first begin with a space."""
    line = re.sub(r"[\r\n]", " ", line)
    current, size = "", 0
    for char in line:
        width = len(char.encode())
        if size + width > 75:
            yield current
            current, size = " ", 1
        current += char
        size += width
    yield current


_LINE = re.compile(r'([A-Za-z0-9-]+)((?:;[A-Za-z0-9-]+=(?:"[^"]*"|[^";:,]*)(?:,(?:"[^"]*"|[^";:,]*))*)*):(.*)', re.S)  # fmt: skip
_PARAM = re.compile(r';([A-Za-z0-9-]+)=((?:"[^"]*"|[^";:,]*)(?:,(?:"[^"]*"|[^";:,]*))*)')


def parse(text: str) -> Component:
    """The ``VCALENDAR`` in ``text``; ``ValueError`` when there is none. Lines that cannot be
    read are left out."""
    if len(text) > MAX_SIZE:
        raise ValueError("the calendar file is too large")
    unfolded = re.sub(r"\r?\n[ \t]", "", text.replace("\ufeff", ""))
    root: Component | None = None
    open_: list[Component] = []
    for line in re.split(r"\r?\n", unfolded):
        match = _LINE.fullmatch(line)
        if match is None:
            continue
        name, value = match[1].upper(), match[3]
        if name == "BEGIN":
            component = Component(value.strip().upper())
            if open_:
                open_[-1].children.append(component)
            elif root is None and component.name == "VCALENDAR":
                root = component
            else:
                continue
            open_.append(component)
        elif name == "END":
            if open_ and open_[-1].name == value.strip().upper():
                open_.pop()
        elif open_:
            params = {key.upper(): v.replace('"', "") for key, v in _PARAM.findall(match[2])}
            open_[-1].properties.append(Property(name, value, params))
    if root is None:
        raise ValueError("not a calendar file")
    return root


def timezone(zone: ZoneInfo, first: datetime, last: datetime) -> Component:
    """The ``VTIMEZONE`` of ``zone`` from ``first`` to ``last``: when its clocks change."""
    result = Component("VTIMEZONE")
    result.add("TZID", zone.key)
    start = datetime(first.year, 1, 1, tzinfo=UTC)
    before = start.astimezone(zone)
    groups: dict[tuple[str, str, str, bool], list[datetime]] = defaultdict(list)

    def note(at: datetime, old: timedelta, new: datetime) -> None:
        # a change is written in the local time that was used just before it
        local = (at + old).replace(tzinfo=None)
        key = (_offset(old), _offset(new.utcoffset()), new.tzname() or "", bool(new.dst()))
        groups[key].append(local)

    note(start, before.utcoffset() or timedelta(), before)
    end = datetime(last.year + 1, 1, 1, tzinfo=UTC)
    while start < end:
        after = start + timedelta(days=1)
        if after.astimezone(zone).utcoffset() != start.astimezone(zone).utcoffset():
            low, high = start, after
            while high - low > timedelta(minutes=1):
                middle = low + timedelta(minutes=int((high - low).total_seconds() // 120))
                if middle.astimezone(zone).utcoffset() == start.astimezone(zone).utcoffset():
                    low = middle
                else:
                    high = middle
            note(high, low.astimezone(zone).utcoffset() or timedelta(), high.astimezone(zone))
        start = after
    for (old, new, name, summer), moments in groups.items():
        part = Component("DAYLIGHT" if summer else "STANDARD")
        part.add("DTSTART", f"{moments[0]:%Y%m%dT%H%M%S}")
        part.add("TZOFFSETFROM", old)
        part.add("TZOFFSETTO", new)
        if name:
            part.add("TZNAME", name)
        for moment in moments[1:]:
            part.add("RDATE", f"{moment:%Y%m%dT%H%M%S}")
        result.children.append(part)
    return result


def _offset(value: timedelta | None) -> str:
    minutes = int((value or timedelta()).total_seconds() // 60)
    return f"{'-' if minutes < 0 else '+'}{abs(minutes) // 60:02d}{abs(minutes) % 60:02d}"
