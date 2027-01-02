# SPDX-License-Identifier: Apache-2.0
"""Exact amounts: rounding, splitting and taxes, the same in Python, in SQL
(:mod:`modora.db.amounts`) and in the client (``frontend/packages/core/src/amounts.ts``).

Amounts are counted in *units* of a currency, whole numbers of its smallest step (cents), and
everything between is a fraction of whole numbers, so nothing is lost on the way. One rule makes
parts add up: **what belongs together is rounded together** (:func:`share`). The sum of the exact
parts is rounded, each part is rounded down, and the units still missing go to the parts that
lost most. Which parts those are depends on the parts, never on their order.

Taxes (:func:`compute_taxes`) are such parts: a tax is rounded once for the document and then
shared out over its lines.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Context, Decimal
from fractions import Fraction
from functools import lru_cache

__all__ = [
    "Line",
    "LineTaxes",
    "Tax",
    "Taxes",
    "add",
    "amount",
    "compute_taxes",
    "convert",
    "exact",
    "multiply",
    "ordered",
    "price_without",
    "round_amount",
    "share",
    "split",
    "tax_terms",
    "units",
]

type Number = int | float | Decimal

CENT = Decimal("0.01")
_DIGITS = Context(prec=15, rounding=ROUND_HALF_UP)
_WIDE = Context(prec=60, rounding=ROUND_HALF_UP)


def exact(value: Number) -> Decimal:
    """The decimal number a float stands for: 0.1 is a tenth, and the digits a float cannot
    hold (``3 * 1.005`` is ``3.0149999999999997``) are noise."""
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{value} is not an amount")
        return _DIGITS.create_decimal(repr(value)) if abs(value) < 1e12 else Decimal(repr(value))
    return Decimal(value)


def _nearest(numerator: int, divisor: int) -> int:
    """``numerator / divisor`` (``divisor > 0``) as a whole number, half away from zero."""
    found = (2 * abs(numerator) + divisor) // (2 * divisor)
    return -found if numerator < 0 else found


def units(step: Decimal, *factors: Number) -> int:
    """The product of ``factors`` in units of ``step``, rounded once, half away from zero."""
    top, bottom = 1, 1
    for factor in factors:
        n, d = exact(factor).as_integer_ratio()
        top, bottom = top * n, bottom * d
    n, d = step.as_integer_ratio()
    return _nearest(top * d, bottom * n)


def amount(count: int, step: Decimal) -> float:
    """``count`` units of ``step`` as an amount."""
    return float(_WIDE.multiply(Decimal(count), step))


def round_amount(value: Number, step: Decimal = CENT) -> float:
    """``value`` rounded to a multiple of ``step``, half away from zero."""
    return amount(units(step, value), step)


def multiply(*factors: Number, step: Decimal = CENT) -> float:
    """The product of ``factors`` rounded once: ``multiply(quantity, price, step=step)``."""
    return amount(units(step, *factors), step)


def convert(value: Number, source: Number, target: Number, step: Decimal = CENT) -> float:
    """``value`` of one currency in another, by the rate of each against a third:
    ``value / source * target``, rounded once to ``step`` of the other."""
    top, bottom = exact(value).as_integer_ratio()
    for rate, up in ((target, True), (source, False)):
        n, d = exact(rate).as_integer_ratio()
        if n <= 0:
            raise ValueError("a rate is more than zero")
        top, bottom = (top * n, bottom * d) if up else (top * d, bottom * n)
    n, d = step.as_integer_ratio()
    return amount(_nearest(top * d, bottom * n), step)


def add(values: Iterable[Number]) -> float:
    """The sum of amounts, without the noise adding floats leaves (0.1 + 0.2)."""
    total = Decimal(0)
    for value in values:
        total = _WIDE.add(total, exact(value))
    return float(total)


def share(numerators: Sequence[int], divisor: int) -> list[int]:
    """Whole numbers for the fractions ``numerators[i] / divisor`` which add up to their sum,
    rounded half away from zero. Each is its fraction rounded up or down. The opposite fractions
    get the opposite numbers, so a refund takes back what was charged."""
    if divisor <= 0:
        raise ValueError("a divisor is more than zero")
    total = sum(numerators)
    parts = [n // divisor for n in numerators]
    missing = _nearest(total, divisor) - sum(parts)
    if missing:
        turn = -1 if total < 0 else 1  # equal fractions: the first, in a refund the last
        order = sorted(
            range(len(parts)),
            key=lambda i: (-(numerators[i] % divisor), -numerators[i], turn * i),
        )
        for i in order[:missing]:
            parts[i] += 1
    return parts


def split(total: Number, weights: Sequence[Number], step: Decimal = CENT) -> list[float]:
    """``total`` split in proportion to ``weights``: the parts add up to it to the last digit.
    Weights that add up to nothing count as equal ones."""
    if not weights:
        return []
    ratios = [exact(weight).as_integer_ratio() for weight in weights]
    common = math.lcm(*(d for _n, d in ratios))
    whole = [n * (common // d) for n, d in ratios]
    divisor = sum(whole)
    if not divisor:
        whole, divisor = [1] * len(weights), len(weights)
    count = units(step, total) * (1 if divisor > 0 else -1)
    return [amount(part, step) for part in share([count * w for w in whole], abs(divisor))]


# ---------------------------------------------------------------------------- taxes
@dataclass(frozen=True, slots=True)
class Tax:
    """A tax as the computation needs it: ``rate`` percent of the price, or ``fixed`` for each
    unit of the quantity. ``included``: it is in the price already. ``in_base``: the taxes after
    it (by ``sequence``, then ``id``) are also paid on it."""

    id: int
    rate: Number = 0
    fixed: Number | None = None
    included: bool = False
    in_base: bool = False
    sequence: int = 0


@dataclass(frozen=True, slots=True)
class Line:
    """A line of a document. ``discount`` is in percent."""

    price: Number
    quantity: Number = 1
    discount: Number = 0
    taxes: tuple[Tax, ...] = ()


@dataclass(slots=True)
class LineTaxes:
    """What a line comes to: without taxes, with them, and each tax by its id."""

    untaxed: float
    total: float
    taxes: dict[int, float]


@dataclass(slots=True)
class Taxes:
    """What a document comes to. ``bases`` holds what each tax was computed on."""

    untaxed: float = 0.0
    tax: float = 0.0
    total: float = 0.0
    lines: list[LineTaxes] = field(default_factory=list)
    taxes: dict[int, float] = field(default_factory=dict)
    bases: dict[int, float] = field(default_factory=dict)


type Terms = dict[int | None, Fraction]
"""A tax as a sum: a factor of the amount of the line (``None``) and one of each fixed tax."""


def ordered(taxes: Iterable[Tax]) -> tuple[Tax, ...]:
    """Each tax once, in the order they are computed."""
    return tuple(sorted({t.id: t for t in taxes}.values(), key=lambda t: (t.sequence, t.id)))


def _percent(rate: Number) -> Fraction:
    return Fraction(exact(rate)) / 100


def _by_net(taxes: Sequence[Tax]) -> list[Terms]:
    """Each tax as factors of the price without taxes and of the fixed taxes."""
    found: list[Terms] = []
    base: Terms = {None: Fraction(1)}
    for tax in taxes:
        if tax.fixed is not None:
            terms: Terms = {tax.id: Fraction(1)}
        else:
            rate = _percent(tax.rate)
            terms = {key: rate * factor for key, factor in base.items()}
        found.append(terms)
        if tax.in_base:
            base = dict(base)
            for key, factor in terms.items():
                base[key] = base.get(key, Fraction(0)) + factor
    return found


def _included(taxes: Sequence[Tax], by_net: Sequence[Terms]) -> Terms:
    """What the taxes in the price add to the price without taxes."""
    inside: Terms = {None: Fraction(1)}
    for tax, terms in zip(taxes, by_net, strict=True):
        if tax.included:
            for key, factor in terms.items():
                inside[key] = inside.get(key, Fraction(0)) + factor
    if inside[None] <= 0:
        raise ValueError("taxes in the price take all of it")
    return inside


def tax_terms(taxes: Sequence[Tax]) -> list[Terms]:
    """Each of ``taxes`` (as :func:`ordered`) as factors of what the line comes to at its price
    and of the fixed taxes: the plan the three implementations share."""
    by_net = _by_net(taxes)
    inside = _included(taxes, by_net)
    whole = inside.pop(None)
    plan: list[Terms] = []
    for terms in by_net:
        of_net = terms.get(None, Fraction(0))
        found: Terms = {None: of_net / whole}
        for key in terms.keys() | inside.keys():
            if key is not None:
                factor = terms.get(key, Fraction(0)) - of_net * inside.get(key, 0) / whole
                if factor:
                    found[key] = factor
        plan.append(found)
    return plan


@lru_cache(maxsize=512)
def _plan(
    taxes: tuple[Tax, ...],
) -> tuple[tuple[Tax, ...], tuple[tuple[int, tuple[tuple[int | None, int], ...]], ...]]:
    """The taxes in their order, and for each a divisor and its terms in whole numbers."""
    row = ordered(taxes)
    found = []
    for terms in tax_terms(row):
        divisor = math.lcm(*(f.denominator for f in terms.values()))
        found.append((
            divisor,
            tuple((key, f.numerator * (divisor // f.denominator)) for key, f in terms.items()),
        ))  # fmt: skip
    return row, tuple(found)


def compute_taxes(lines: Sequence[Line], step: Decimal = CENT) -> Taxes:
    """The taxes of a document. Every tax is computed on the sum of its lines, rounded once and
    shared out over them, so that the lines add up to the document, and the order of the lines
    and of their taxes changes nothing."""
    gross: list[int] = []
    taxed: list[tuple[Tax, ...]] = []
    wanted: dict[int, list[tuple[int, int, int]]] = {}
    for index, line in enumerate(lines):
        count = units(step, line.price, line.quantity, 100 - exact(line.discount), CENT)
        gross.append(count)
        taxes, plan = _plan(line.taxes)
        taxed.append(taxes)
        fixed: dict[int | None, int] = {
            tax.id: units(step, tax.fixed, line.quantity)
            for tax in taxes if tax.fixed is not None
        }  # fmt: skip
        fixed[None] = count
        for tax, (divisor, terms) in zip(taxes, plan, strict=True):
            top = sum(fixed[key] * factor for key, factor in terms)
            wanted.setdefault(tax.id, []).append((index, top, divisor))
    found: list[dict[int, int]] = [{} for _ in lines]
    for tax_id, rows in wanted.items():
        common = math.lcm(*(divisor for _i, _top, divisor in rows))
        parts = share([top * (common // divisor) for _i, top, divisor in rows], common)
        for (index, _top, _divisor), part in zip(rows, parts, strict=True):
            found[index][tax_id] = part

    result = Taxes()
    totals: dict[int, int] = {}
    bases: dict[int, int] = {}
    untaxed = whole = 0
    for count, taxes, parts in zip(gross, taxed, found, strict=True):
        net = count - sum(parts[tax.id] for tax in taxes if tax.included)
        base = net
        for tax in taxes:
            totals[tax.id] = totals.get(tax.id, 0) + parts[tax.id]
            bases[tax.id] = bases.get(tax.id, 0) + base
            if tax.in_base:
                base += parts[tax.id]
        total = net + sum(parts.values())
        untaxed += net
        whole += total
        result.lines.append(LineTaxes(
            amount(net, step), amount(total, step),
            {tax.id: amount(parts[tax.id], step) for tax in taxes},
        ))  # fmt: skip
    result.untaxed, result.total = amount(untaxed, step), amount(whole, step)
    result.tax = amount(whole - untaxed, step)
    result.taxes = {key: amount(value, step) for key, value in totals.items()}
    result.bases = {key: amount(value, step) for key, value in bases.items()}
    return result


def price_without(price: Number, taxes: Iterable[Tax], step: Decimal = CENT) -> float:
    """A price of one unit without the taxes it includes: for a customer who pays others."""
    row = ordered(taxes)
    inside = _included(row, _by_net(row))
    whole = inside.pop(None)
    fixed = {tax.id: Fraction(exact(tax.fixed)) for tax in row if tax.fixed is not None}
    net = Fraction(exact(price)) - sum(fixed[key] * f for key, f in inside.items() if key)
    net = net / whole / Fraction(step)
    return amount(_nearest(net.numerator, net.denominator), step)
