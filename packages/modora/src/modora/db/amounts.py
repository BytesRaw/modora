# SPDX-License-Identifier: Apache-2.0
"""Exact amounts in SQL: the computations of :mod:`modora.tools.amounts` for many documents in
one statement.

PostgreSQL computes with ``numeric``, which is exact. SQLite has floats and whole numbers of 64
bits: what may be longer goes through functions of each connection (:data:`SQLITE_FUNCTIONS`),
and an overflow is an error, never a wrong amount.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.functions import FunctionElement

from modora.tools import amounts

__all__ = ["amount", "amount_step", "split_select", "taxes_select", "units"]


class _Function(FunctionElement[Any]):
    type = sa.BigInteger()


class units(_Function):
    """``units(step, factor, …)``: the product in units of ``step``, rounded once."""

    inherit_cache = True
    name = "modora_units"


class amount(_Function):
    """``amount(units, step)``: units as an amount."""

    inherit_cache = True
    name = "modora_amount"
    type = sa.Numeric(asdecimal=False)


class amount_step(_Function):
    """``amount_step(rounding, decimal_places)``: the smallest step of a currency."""

    inherit_cache = True
    name = "modora_step"
    type = sa.Numeric(asdecimal=False)


class _whole(_Function):
    """``floor(units * factor / divisor)``."""

    inherit_cache = True
    name = "modora_whole"


class _rest(_Function):
    """What :class:`_whole` leaves, in parts of ``divisor``."""

    inherit_cache = True
    name = "modora_rest"


class _div(_Function):
    """Whole division of numbers that are not negative."""

    inherit_cache = True
    name = "modora_div"


def _arguments(element: Any, compiler: Any, kw: Any) -> list[str]:
    return [compiler.process(clause, **kw) for clause in element.clauses]


def _numeric(element: Any, compiler: Any, kw: Any) -> list[str]:
    return [f"CAST({text} AS NUMERIC)" for text in _arguments(element, compiler, kw)]


@compiles(units, "sqlite")
@compiles(amount, "sqlite")
@compiles(amount_step, "sqlite")
@compiles(_whole, "sqlite")
@compiles(_rest, "sqlite")
def _function_sqlite(element: Any, compiler: Any, **kw: Any) -> str:
    return f"{element.name}({', '.join(_arguments(element, compiler, kw))})"


@compiles(units, "postgresql")
def _units_pg(element: units, compiler: Any, **kw: Any) -> str:
    step, *factors = _numeric(element, compiler, kw)
    product = " * ".join(factors)
    return f"(sign({product}) * div(2 * abs({product}) + {step}, 2 * {step}))"


@compiles(amount, "postgresql")
def _amount_pg(element: amount, compiler: Any, **kw: Any) -> str:
    count, step = _numeric(element, compiler, kw)
    return f"({count} * {step})"


@compiles(amount_step, "postgresql")
def _amount_step_pg(element: amount_step, compiler: Any, **kw: Any) -> str:
    rounding, places = _numeric(element, compiler, kw)
    return f"coalesce(nullif({rounding}, 0), power(CAST(10 AS NUMERIC), -{places}))"


@compiles(_whole, "postgresql")
def _whole_pg(element: _whole, compiler: Any, **kw: Any) -> str:
    count, factor, divisor = _numeric(element, compiler, kw)
    # div() cuts towards zero: one less below zero, unless nothing is left
    product = f"{count} * {factor}"
    return (
        f"(div({product}, {divisor}) - CASE WHEN mod({product}, {divisor}) < 0 THEN 1 ELSE 0 END)"
    )


@compiles(_rest, "postgresql")
def _rest_pg(element: _rest, compiler: Any, **kw: Any) -> str:
    count, factor, divisor = _numeric(element, compiler, kw)
    return f"mod(mod({count} * {factor}, {divisor}) + {divisor}, {divisor})"


@compiles(_div, "postgresql")
def _div_pg(element: _div, compiler: Any, **kw: Any) -> str:
    return f"div({', '.join(_numeric(element, compiler, kw))})"


@compiles(_div, "sqlite")
def _div_sqlite(element: _div, compiler: Any, **kw: Any) -> str:
    top, bottom = _arguments(element, compiler, kw)
    return f"(({top}) / ({bottom}))"


def _sqlite_units(step: Any, *factors: Any) -> int | None:
    if step is None or None in factors:
        return None
    return amounts.units(amounts.exact(_number(step)), *map(_number, factors))


def _number(value: Any) -> Any:
    return Decimal(value) if isinstance(value, str) else value


def _sqlite_amount(count: Any, step: Any) -> float | None:
    if count is None or step is None:
        return None
    return amounts.amount(int(count), amounts.exact(_number(step)))


def _sqlite_step(rounding: Any, places: Any) -> float:
    return float(rounding or Decimal(1).scaleb(-int(places or 0)))


def _sqlite_whole(count: int, factor: Any, divisor: Any) -> int:
    return count * int(factor) // int(divisor)


def _sqlite_rest(count: int, factor: Any, divisor: Any) -> int:
    return count * int(factor) % int(divisor)


SQLITE_FUNCTIONS = {
    "modora_units": (-1, _sqlite_units),
    "modora_amount": (2, _sqlite_amount),
    "modora_step": (2, _sqlite_step),
    "modora_whole": (3, _sqlite_whole),
    "modora_rest": (3, _sqlite_rest),
}
"""The functions a SQLite connection needs: name, number of arguments, function."""


def _shared(rows: Any, group: Sequence[str]) -> Any:
    """:func:`modora.tools.amounts.share` over ``rows``, one per fraction: the columns of
    ``group``, ``line`` (a whole number, their order), and the fraction as ``whole`` and ``rest``
    in parts of ``divisor``."""
    keys = [rows.c[name] for name in group]
    wholes = sa.func.sum(rows.c.whole).over(partition_by=keys)
    rests = sa.func.sum(rows.c.rest).over(partition_by=keys)
    summed = sa.select(
        *keys, rows.c.line, rows.c.whole, rows.c.rest, rows.c.divisor,
        wholes.label("wholes"), rests.label("rests"),
    ).subquery()  # fmt: skip
    s = summed.c
    below = s.wholes + _div(s.rests, s.divisor) < 0  # the sum is less than zero
    missing = _div(2 * s.rests + s.divisor - sa.case((below, 1), else_=0), 2 * s.divisor)
    turn = sa.case((below, -s.line), else_=s.line)
    place = sa.func.row_number().over(
        partition_by=[s[name] for name in group],
        order_by=[s.rest.desc(), s.whole.desc(), turn],
    )
    ranked = sa.select(
        *[s[name] for name in group], s.line, s.whole,
        missing.label("missing"), place.label("place"),
    ).subquery()  # fmt: skip
    r = ranked.c
    part = r.whole + sa.case((r.place <= r.missing, 1), else_=0)
    columns: list[Any] = [r[name] for name in group]
    return sa.select(*columns, r.line, sa.cast(part, sa.BigInteger).label("units"))


def split_select(rows: Any) -> sa.Select[Any]:
    """:func:`modora.tools.amounts.split` for many totals. ``rows`` has a row per part:
    ``document``, ``line``, ``total`` (that of the document, in units) and ``weight`` (up to six
    decimals). The result has ``document``, ``line`` and ``units``."""
    weight = units(sa.literal("0.000001", sa.String), rows.c.weight)
    weighed = sa.select(
        rows.c.document, rows.c.line, rows.c.total, weight.label("weight"),
        sa.func.sum(weight).over(partition_by=rows.c.document).label("all"),
        sa.func.count().over(partition_by=rows.c.document).label("count"),
    ).subquery()  # fmt: skip
    w = weighed.c
    turn = sa.case((w.all < 0, -1), else_=1)
    factor = sa.case((w.all == 0, 1), else_=w.weight * turn)
    divisor = sa.case((w.all == 0, w.count), else_=sa.func.abs(w.all))
    parts = sa.select(
        w.document, w.line,
        _whole(w.total, factor, divisor).label("whole"),
        _rest(w.total, factor, divisor).label("rest"),
        sa.cast(divisor, sa.Numeric).label("divisor"),
    ).subquery()  # fmt: skip
    return _shared(parts, ["document"])


def taxes_select(lines: Any, sets: Mapping[int, Sequence[amounts.Tax]]) -> sa.Select[Any]:
    """:func:`modora.tools.amounts.compute_taxes` for many documents. ``lines`` has a row per
    line: ``document``, ``line``, ``units`` (what it comes to at its price), ``quantity``,
    ``step`` and ``taxes``, a key of ``sets``. The result has a row per line and tax:
    ``document``, ``tax``, ``line`` and ``units``."""
    plans = {
        key: list(zip(taxes, amounts.tax_terms(taxes), strict=True))
        for key, found in sets.items() if (taxes := amounts.ordered(found))
    }  # fmt: skip
    divisors: dict[int, int] = {}
    for plan in plans.values():
        for tax, terms in plan:
            divisors[tax.id] = math.lcm(
                divisors.get(tax.id, 1), *(f.denominator for f in terms.values())
            )
    rows: list[tuple[Any, ...]] = []
    for key, plan in plans.items():
        fixed = {tax.id: str(amounts.exact(tax.fixed)) for tax, _t in plan if tax.fixed is not None}
        for tax, terms in plan:
            divisor = divisors[tax.id]
            for source, f in terms.items():
                rows.append((
                    key, tax.id, "" if source is None else fixed[source],
                    str(f.numerator * (divisor // f.denominator)), str(divisor),
                ))  # fmt: skip
    if not rows:  # no line has a tax
        rows.append((0, 0, "", "0", "1"))
        lines = sa.select(lines).where(sa.false()).subquery()
    columns = [sa.column("taxes", sa.Integer), sa.column("tax", sa.Integer)]
    columns += [sa.column(name, sa.String) for name in ("fixed", "factor", "divisor")]
    terms = sa.values(*columns, name="tax_terms").data(rows).cte("tax_terms")
    t = terms.c
    of = sa.case(
        (t.fixed == "", lines.c.units),
        else_=units(lines.c.step, sa.func.nullif(t.fixed, ""), lines.c.quantity),
    )
    each = (
        sa.select(
            lines.c.document, t.tax, lines.c.line,
            sa.func.sum(_whole(of, t.factor, t.divisor)).label("whole"),
            sa.func.sum(_rest(of, t.factor, t.divisor)).label("rest"),
            sa.cast(sa.func.min(t.divisor), sa.Numeric).label("divisor"),
        )
        .join_from(lines, terms, lines.c.taxes == t.taxes)
        .group_by(lines.c.document, t.tax, lines.c.line)
        .subquery()
    )  # fmt: skip
    e = each.c
    carried = _div(e.rest, e.divisor)
    parts = sa.select(
        e.document, e.tax, e.line,
        (e.whole + carried).label("whole"),
        (e.rest - carried * e.divisor).label("rest"),
        e.divisor,
    ).subquery()  # fmt: skip
    return _shared(parts, ["document", "tax"])
