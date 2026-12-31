# SPDX-License-Identifier: Apache-2.0
"""The documents the exact amounts are checked with (P27.1, P27.3), the same in Python, in SQL
and in the client: both sides draw them from the same small random numbers.

``python -m`` this file to write ``amount_vectors.json``, which holds examples to read, and one
number per currency that stands for the amounts of all documents.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

from modora.tools.amounts import Line, Tax, compute_taxes, split

FILE = Path(__file__).with_name("amount_vectors.json")
SEED = 27
COUNT = 33_334
"""Documents in each of three currencies: 100,000 in all."""
STEPS = {0: Decimal(1), 2: Decimal("0.01"), 3: Decimal("0.001")}

VAT = Tax(1, rate=15, sequence=10)
REDUCED = Tax(2, rate=5, sequence=10)
VAT_IN = Tax(3, rate=15, included=True, sequence=10)
REDUCED_IN = Tax(4, rate=5.5, included=True, sequence=11)
EXCISE = Tax(5, rate=50, in_base=True, sequence=5)
DEPOSIT = Tax(6, fixed=0.25, sequence=20)
ECO_IN = Tax(7, fixed=0.135, included=True, in_base=True, sequence=1)
WITHHELD = Tax(8, rate=-2.375, sequence=30)

SETS: list[tuple[Tax, ...]] = [
    (), (VAT,), (REDUCED,), (VAT_IN,), (EXCISE, VAT), (VAT, DEPOSIT), (ECO_IN, VAT_IN),
    (VAT, WITHHELD), (VAT_IN, REDUCED_IN), (ECO_IN, VAT),
]  # fmt: skip
DISCOUNTS = [0, 0, 0, 5, 12.5, 33.33]


class Numbers:
    """Random whole numbers (xorshift, 32 bits): a few lines in any language."""

    def __init__(self, seed: int) -> None:
        self.state = seed

    def below(self, limit: int) -> int:
        x = self.state
        x ^= (x << 13) & 0xFFFFFFFF
        x ^= x >> 17
        x ^= (x << 5) & 0xFFFFFFFF
        self.state = x
        return x % limit


def documents(places: int, count: int) -> Iterator[list[tuple[Line, int]]]:
    """``count`` documents in a currency with ``places`` decimals: their lines, each with the
    number of its taxes in :data:`SETS`. Some quantities are less than zero (returns)."""
    numbers = Numbers(SEED + places)
    for _ in range(count):
        lines = []
        for _line in range(1 + numbers.below(6)):
            price = (1 + numbers.below(200_000)) / 10**places
            amount = 1 + numbers.below(5_000)
            quantity = amount / (1000 if numbers.below(4) == 0 else 100)
            if numbers.below(10) == 0:
                quantity = -quantity
            discount = DISCOUNTS[numbers.below(len(DISCOUNTS))]
            taxes = numbers.below(len(SETS))
            lines.append((Line(price, quantity, discount, SETS[taxes]), taxes))
        yield lines


def counted(value: float, places: int) -> int:
    return round(value * 10**places)


class Digest:
    """One number for many: it changes when any of them, or their order, does."""

    def __init__(self) -> None:
        self.value = 7

    def add(self, number: int) -> None:
        self.value = (self.value * 1_000_003 + number) % 2_147_483_647


def digest_of(places: int, rows: Iterable[tuple[list[int], list[int]]]) -> int:
    """``rows``: for each document the taxes of its lines and the parts of its split."""
    digest = Digest()
    for taxes, parts in rows:
        for number in (*taxes, *parts):
            digest.add(number)
    return digest.value


def weights_of(lines: list[tuple[Line, int]]) -> list[float]:
    return [abs(float(line.quantity)) for line, _taxes in lines]


def computed(places: int, count: int = COUNT) -> Iterator[tuple[list[int], list[int]]]:
    """In Python: the taxes of each line by id, and the total split by the quantities."""
    step = STEPS[places]
    for lines in documents(places, count):
        result = compute_taxes([line for line, _taxes in lines], step)
        taxes = [counted(line.taxes[key], places)
                 for line in result.lines for key in sorted(line.taxes)]  # fmt: skip
        parts = [counted(part, places) for part in split(result.total, weights_of(lines), step)]
        assert sum(counted(line.total, places) for line in result.lines) == counted(
            result.total, places
        )
        assert sum(parts) == counted(result.total, places)
        yield taxes, parts


def example(places: int, lines: list[tuple[Line, int]]) -> dict[str, Any]:
    found = compute_taxes([line for line, _taxes in lines], STEPS[places])
    return {
        "step": float(STEPS[places]),
        "lines": [{"price": line.price, "quantity": line.quantity, "discount": line.discount,
                   "taxes": taxes} for line, taxes in lines],
        "result": {
            "untaxed": found.untaxed, "tax": found.tax, "total": found.total,
            "taxes": found.taxes, "bases": found.bases,
            "lines": [{"untaxed": line.untaxed, "total": line.total, "taxes": line.taxes}
                      for line in found.lines],
        },
        "split": split(found.total, weights_of(lines), STEPS[places]),
    }  # fmt: skip


def write() -> None:
    names = ("id", "rate", "fixed", "included", "in_base", "sequence")
    examples = [example(places, lines) for places in STEPS for lines in documents(places, 12)]
    cash = [(Line(price, 3, 0, (VAT,)), 1) for price in (0.35, 1.15, 7.05)]
    STEPS[5] = Decimal("0.05")
    examples.append(example(5, cash))
    del STEPS[5]
    content = {
        "about": "Written by amount_documents.py; read by Python, SQL and the client.",
        "seed": SEED, "count": COUNT, "discounts": DISCOUNTS,
        "sets": [[{name: getattr(tax, name) for name in names} for tax in row] for row in SETS],
        "digests": {str(places): digest_of(places, computed(places)) for places in STEPS},
        "examples": examples,
    }  # fmt: skip
    FILE.write_text(json.dumps(content, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    write()
