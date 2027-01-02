# SPDX-License-Identifier: Apache-2.0
"""What lines that are matched settle of each other: the arithmetic alone.

A debt is settled in its own currency. What is paid later in another one counts as much as it
was worth on the day it was paid. Amounts in the currency of the company that are left over by
that are no debt any more, but the gain or loss of the exchange.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Protocol

from modora.tools import amounts


@dataclass(frozen=True, slots=True)
class Item:
    """What is open of a line: ``home`` in the currency of the company and ``own`` in the
    ``currency`` of the line (the same when it has no other), debit above zero."""

    id: int
    day: date
    home: float
    own: float
    currency: int


@dataclass(frozen=True, slots=True)
class Part:
    """What a match takes of a line."""

    id: int
    home: float
    own: float


class Worth(Protocol):
    """:class:`~.rates.Rates`, as this module needs it."""

    def convert(self, value: float, source: int, target: int, day: date) -> float: ...
    def step(self, currency: int) -> float: ...


def _share(total: float, taken: float, whole: float, step: float) -> float:
    """The part of ``total`` that ``taken`` is of ``whole``."""
    left = amounts.add([whole, -taken])
    return amounts.split(total, [taken, left], Decimal(str(step)))[0]


def settle(items: Sequence[Item], home: int, worth: Worth, full: bool = False) -> list[Part]:
    """What each of ``items`` gives, the oldest debts first. ``home`` is the currency of the
    company. With ``full`` all of them are settled, whatever the rates say."""
    if full:
        return [Part(item.id, item.home, item.own) for item in items]
    order = sorted(items, key=lambda item: (item.day, item.id))
    rest = {item.id: item for item in order if item.own}
    debits = [item.id for item in order if item.own > 0]
    credits = [item.id for item in order if item.own < 0]
    given: dict[int, list[Part]] = {}

    def take(item: Item, home_part: float, own_part: float) -> None:
        given.setdefault(item.id, []).append(Part(item.id, home_part, own_part))
        rest[item.id] = Item(
            item.id, item.day, amounts.add([item.home, -home_part]),
            amounts.add([item.own, -own_part]), item.currency,
        )  # fmt: skip

    while debits and credits:
        pair = sorted((rest[debits[0]], rest[credits[0]]), key=lambda x: (x.day, x.id))
        debt, payment = pair
        owed, close = abs(debt.own), 0.0
        if debt.currency == payment.currency:
            paid = abs(payment.own)
        else:
            paid = abs(worth.convert(payment.home, home, debt.currency, payment.day))
            # one cent of the payment may be more than one of the debt
            cent = worth.convert(worth.step(home), home, debt.currency, payment.day)
            close = worth.step(debt.currency) + cent
        done = []
        if abs(amounts.add([owed, -paid])) <= close:
            take(debt, debt.home, debt.own)
            take(payment, payment.home, payment.own)
            done = [debt, payment]
        elif owed < paid:
            take(debt, debt.home, debt.own)
            take(payment, _share(payment.home, owed, paid, worth.step(home)),
                 _share(payment.own, owed, paid, worth.step(payment.currency)))  # fmt: skip
            done = [debt]
        else:
            own = paid if debt.own > 0 else -paid
            take(debt, _share(debt.home, paid, owed, worth.step(home)) if debt.currency != home
                 else own, own)  # fmt: skip
            take(payment, payment.home, payment.own)
            done = [payment]
        for item in done:
            (debits if item.id in debits else credits).remove(item.id)
    return [
        Part(id_, amounts.add(p.home for p in parts), amounts.add(p.own for p in parts))
        for id_, parts in given.items()
    ]
