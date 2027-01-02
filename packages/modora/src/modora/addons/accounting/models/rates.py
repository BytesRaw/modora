# SPDX-License-Identifier: Apache-2.0
"""The exchange rates the books use: those of a day, read once for many lines."""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterable
from datetime import date
from typing import Any

import sqlalchemy as sa

from modora import _
from modora.exceptions import UserError
from modora.tools import amounts


class Rates:
    """What the currencies of ``ids`` were worth for ``company`` on any day up to ``last``, in
    one query. The rule is that of ``locale.currency``: the last rate on or before the day, one
    of the company before one for all. But books are not kept with a rate that is missing: where
    a currency would silently count as 1, this says so (:meth:`convert`)."""

    def __init__(self, company: Any, ids: Iterable[int], last: date) -> None:
        self.company = company.sudo()
        self.home = self.company.currency_id
        env = self.company.env
        known = sorted({self.home.id, *ids})
        self.currencies = {one.id: one for one in env["locale.currency"].browse(known)}
        rates = env["locale.currency.rate"].sudo()
        rates.flush_model()
        table = rates._sa_table
        stmt = (
            sa.select(table.c.currency_id, table.c.company_id, table.c.date, table.c.rate)
            .where(table.c.currency_id.in_(known), table.c.date <= last,
                   sa.or_(table.c.company_id.is_(None), table.c.company_id == company.id))
            .order_by(table.c.date, table.c.id)
        )  # fmt: skip
        self._days: dict[tuple[int, bool], list[date]] = defaultdict(list)
        self._rates: dict[tuple[int, bool], list[float]] = defaultdict(list)
        for currency, own, day, rate in env.cr.execute(stmt).all() if len(known) > 1 else ():
            self._days[currency, own is not None].append(day)
            self._rates[currency, own is not None].append(float(rate))

    def _given(self, currency: int, day: date) -> float | None:
        for key in ((currency, True), (currency, False)):
            place = bisect_right(self._days.get(key, []), day)
            if place:
                return self._rates[key][place - 1]
        return None

    def _pair(self, source: int, target: int, day: date) -> tuple[float, float]:
        """The rates of two currencies on ``day``, or what is missing."""
        found = {currency: self._given(currency, day) for currency in (source, target)}
        for currency, rate in found.items():
            if rate is None and not self._is_reference(currency, found, day):
                raise UserError(_(
                    "There is no exchange rate of {currency} for {date}. Add it in Settings > "
                    "Currencies.", currency=self.currencies[currency].name, date=day,
                ))  # fmt: skip
        return found[source] or 1.0, found[target] or 1.0

    def _is_reference(
        self, currency: int, found: dict[int, float | None], day: date
    ) -> bool:  # fmt: skip
        """Rates are told against one currency, which has the rate 1 or none at all. So a rate is
        missing where two have none, and where the company's own is 1."""
        if sum(rate is None for rate in found.values()) > 1 or self._given(self.home.id, day) == 1:
            return False
        env = self.company.env
        ours = env["locale.currency.rate"].sudo()
        mine = ["|", ("company_id", "=", False), ("company_id", "=", self.company.id)]
        if ours.search([("currency_id", "=", currency), *mine], limit=1):
            return False  # it has rates, but only later ones
        others = env["locale.currency"].sudo().search(
            [("active", "=", True), ("id", "!=", currency), ("rate_ids", "=", False)], limit=1
        )  # fmt: skip
        return not others

    def convert(self, value: float, source: int, target: int, day: date) -> float:
        """``value`` of ``source`` in ``target`` on ``day``, in whole units of ``target``."""
        if source == target or not value:
            return value
        rates = self._pair(source, target, day)
        return amounts.convert(value, *rates, self.currencies[target]._step())

    def step(self, currency: int) -> float:
        """The smallest amount of a currency."""
        return float(self.currencies[currency]._step())
