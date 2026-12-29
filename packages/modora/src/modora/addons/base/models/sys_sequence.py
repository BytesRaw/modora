# SPDX-License-Identifier: Apache-2.0
"""Sequences: numbered references such as ``SO2026-00042``.

``env["sys.sequence"].next_by_code("shop.order")`` returns the next reference of the sequence
with that code for the current company (a sequence without company serves every company).
Numbers are taken with a single ``UPDATE … RETURNING``: the row stays locked until the
transaction ends, so concurrent transactions get distinct numbers and a rolled-back
transaction leaves no gap.

``prefix`` and ``suffix`` may contain placeholders for the date of the reference (the context
key ``sequence_date``, else today in the user's time zone): ``{year}`` (2026), ``{y}`` (26), ``{month}``,
``{day}``, ``{doy}`` (day of the year), ``{week}`` (ISO week), ``{weekday}`` (1 = Monday),
``{hour}``, ``{minute}``, ``{second}``.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

import sqlalchemy as sa

from modora import _
from modora.exceptions import MissingError, ValidationError
from modora.orm import api, fields, models
from modora.tools.timezones import to_local

_PLACEHOLDER = re.compile(r"\{([a-z]+)\}")


def _date_values(moment: datetime) -> dict[str, str]:
    iso = moment.isocalendar()
    return {
        "year": f"{moment.year:04d}",
        "y": f"{moment.year % 100:02d}",
        "month": f"{moment.month:02d}",
        "day": f"{moment.day:02d}",
        "doy": f"{moment.timetuple().tm_yday:03d}",
        "week": f"{iso.week:02d}",
        "weekday": str(iso.weekday),
        "hour": f"{moment.hour:02d}",
        "minute": f"{moment.minute:02d}",
        "second": f"{moment.second:02d}",
    }


PLACEHOLDERS = frozenset(_date_values(datetime(2000, 1, 1)))


def interpolate(text: str | None, moment: datetime) -> str:
    """``text`` with its ``{placeholder}`` names replaced by parts of ``moment``."""
    if not text:
        return ""
    values = _date_values(moment)

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in values:
            raise ValueError(f"unknown placeholder {{{name}}}")
        return values[name]

    return _PLACEHOLDER.sub(replace, text)


class SysSequence(models.Model):
    _name = "sys.sequence"
    _description = "Sequence"
    _order = "name, id"

    name = fields.Char(required=True)
    code = fields.Char(index=True, help="Looked up by next_by_code().")
    prefix = fields.Char()
    suffix = fields.Char()
    padding = fields.Integer(default=0, help="Minimum number of digits (zero-filled).")
    number_next = fields.Integer(default=1, required=True, string="Next number")
    number_increment = fields.Integer(default=1, required=True, string="Step")
    company_id = fields.Many2one("org.company", ondelete="cascade")
    active = fields.Boolean(default=True)

    @api.constrains("prefix", "suffix", "padding", "number_increment")
    def _check_format(self) -> None:
        for sequence in self:
            if sequence.padding < 0 or sequence.padding > 32:
                raise ValidationError(
                    _("Sequence {sequence}: padding must be 0 to 32.", sequence=sequence.name)
                )
            if sequence.number_increment == 0:
                raise ValidationError(
                    _("Sequence {sequence}: the step cannot be zero.", sequence=sequence.name)
                )
            for text in (sequence.prefix, sequence.suffix):
                unknown = set(_PLACEHOLDER.findall(text or "")) - PLACEHOLDERS
                if unknown:
                    raise ValidationError(
                        _(
                            "Sequence {sequence}: unknown placeholder(s) {unknown}.",
                            sequence=sequence.name,
                            unknown=", ".join(sorted(unknown)),
                        )
                    )

    def _moment(self) -> datetime:
        value: Any = self.env.context.get("sequence_date")
        if value is None:
            return to_local(fields.Datetime.now(), self.env.zone)
        if isinstance(value, datetime):
            return value
        if isinstance(value, date):
            return datetime(value.year, value.month, value.day)
        return datetime.fromisoformat(str(value))

    @api.private
    def next_value(self) -> str:
        """Take the next number of this sequence and return the formatted reference."""
        return self.next_values(1)[0]

    @api.private
    def next_values(self, count: int) -> list[str]:
        """Take the next ``count`` numbers at once (one ``UPDATE``, for batch creates)."""
        self.ensure_one()
        if count < 1:
            return []
        sequence = self.sudo()
        sequence.flush_recordset(["number_next", "number_increment"])
        table = sequence._sa_table
        step = table.c.number_increment
        stmt = (
            sa.update(table)
            .where(table.c.id == sequence.id)
            .values(number_next=table.c.number_next + step * count)
            .returning(table.c.number_next - step * count, step)
        )
        row: Any = self.env.cr.execute(stmt).one()
        first, increment = row
        sequence.invalidate_recordset(["number_next"], flush=False)
        moment = self._moment()
        prefix, suffix = interpolate(sequence.prefix, moment), interpolate(sequence.suffix, moment)
        return [
            prefix + str(first + i * increment).zfill(sequence.padding) + suffix
            for i in range(count)
        ]

    @api.private
    def next_by_code(self, code: str) -> str:
        """The next reference of the active sequence ``code`` for the current company.

        A sequence of the company wins over one without company. Raises
        :class:`~modora.exceptions.MissingError` when there is none.
        """
        return self._by_code(code).next_value()

    @api.private
    def next_many_by_code(self, code: str, count: int) -> list[str]:
        """The next ``count`` references of sequence ``code`` (one ``UPDATE``)."""
        return self._by_code(code).next_values(count)

    @api.private
    def _by_code(self, code: str) -> Any:
        company = self.env.company
        candidates = self.sudo().search(
            [("code", "=", code), ("company_id", "in", [*company.ids, None])], order="id"
        )
        chosen = candidates.filtered(lambda s: s.company_id)[:1] or candidates[:1]
        if not chosen:
            raise MissingError(_("No sequence with code {code!r}.", code=code))
        return chosen
