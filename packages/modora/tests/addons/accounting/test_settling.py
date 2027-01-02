# SPDX-License-Identifier: Apache-2.0
"""What lines settle of each other: the arithmetic, without a database."""

from __future__ import annotations

import random
from datetime import date, timedelta
from decimal import Decimal
from typing import ClassVar

from modora.addons.accounting.models.settling import Item, Part, settle
from modora.tools import amounts

EUR, USD, JPY = 1, 2, 3
MAY, JUNE = date(2027, 5, 3), date(2027, 6, 3)


class Worth:
    """One euro is so many dollars and yen, whatever the day, unless a day says otherwise."""

    steps: ClassVar = {EUR: 0.01, USD: 0.01, JPY: 1.0}

    def __init__(self, **june):
        self.may = {EUR: 1.0, USD: 1.10, JPY: 160.0}
        self.june = {**self.may, **{globals()[name]: rate for name, rate in june.items()}}

    def convert(self, value, source, target, day):
        rates = self.june if day >= JUNE else self.may
        rate = rates[target] / rates[source]
        return amounts.multiply(value, rate, step=Decimal(str(self.steps[target])))

    def step(self, currency):
        return self.steps[currency]


def test_the_oldest_is_paid_first():
    parts = settle([
        Item(1, MAY, 100, 100, EUR), Item(2, JUNE, 50, 50, EUR), Item(3, JUNE, -120, -120, EUR),
    ], EUR, Worth())  # fmt: skip
    assert parts == [Part(1, 100, 100), Part(3, -120, -120), Part(2, 20, 20)]


def test_a_part_of_a_debt_in_dollars():
    parts = settle([Item(1, MAY, 900, 1000, USD), Item(2, JUNE, -368, -400, USD)], EUR, Worth())
    assert parts == [Part(1, 360, 400), Part(2, -368, -400)]


def test_dollars_paid_in_euros():
    worth = Worth(USD=1.25)
    parts = settle([Item(1, MAY, 909.09, 1000, USD), Item(2, JUNE, -800, -800, EUR)], EUR, worth)
    assert parts == [Part(1, 909.09, 1000), Part(2, -800, -800)]
    half = settle([Item(1, MAY, 909.09, 1000, USD), Item(2, JUNE, -400, -400, EUR)], EUR, worth)
    assert half == [Part(1, 454.55, 500), Part(2, -400, -400)]
    more = settle([Item(1, MAY, 909.09, 1000, USD), Item(2, JUNE, -900, -900, EUR)], EUR, worth)
    assert more == [Part(1, 909.09, 1000), Part(2, -800, -800)]


def test_a_cent_that_is_more_than_a_yen_stays_nowhere():
    """6.25 euros are 1000 yen, and no amount in euros is 1001."""
    parts = settle([Item(1, MAY, 6.26, 1001, JPY), Item(2, JUNE, -6.25, -6.25, EUR)], EUR, Worth())
    assert parts == [Part(1, 6.26, 1001), Part(2, -6.25, -6.25)]


def test_everything_when_it_is_said():
    items = [Item(1, MAY, 909.09, 1000, USD), Item(2, JUNE, -700, -700, EUR)]
    assert settle(items, EUR, Worth(), full=True) == [Part(1, 909.09, 1000), Part(2, -700, -700)]


def test_nothing_is_given_twice_or_lost():
    """Of any lines: no part is more than its line, or on the other side, and one side is
    settled to the end."""
    dice = random.Random(7)
    worth = Worth(USD=1.0837, JPY=171.3)
    for _ in range(400):
        items = []
        for id_ in range(dice.randint(2, 7)):
            currency, day = dice.choice((EUR, USD, JPY)), MAY + timedelta(days=dice.randint(0, 60))
            step = Decimal(str(Worth.steps[currency]))
            own = amounts.round_amount(dice.choice((-1, 1)) * dice.uniform(1, 9000), step)
            items.append(
                Item(id_, day, worth.convert(own, currency, EUR, day) or 0.01, own, currency)
            )
        parts = {part.id: part for part in settle(items, EUR, worth)}
        left = {1: 0, -1: 0}
        for item in items:
            part = parts.get(item.id, Part(item.id, 0.0, 0.0))
            for given, whole in ((part.own, item.own), (part.home, item.home)):
                assert given * whole >= 0 and abs(given) <= abs(whole)
            left[1 if item.own > 0 else -1] += part.own != item.own
            if part.own == item.own:
                assert part.home == item.home  # nothing remains in the books either
        assert not (left[1] and left[-1])
