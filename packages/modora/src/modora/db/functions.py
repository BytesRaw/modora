# SPDX-License-Identifier: Apache-2.0
"""SQL functions whose syntax differs per database, compiled per dialect.

The ORM uses these constructs instead of branching on the database type.
"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.expression import ColumnElement
from sqlalchemy.sql.functions import FunctionElement
from sqlalchemy.types import NullType

__all__ = ["GRANULARITIES", "date_trunc", "in_ids", "sync_id_sequence"]

GRANULARITIES = ("day", "week", "month", "quarter", "year")


class date_trunc(FunctionElement[Any]):
    """Start of the ``granularity`` period containing a date/datetime value, as a date.

    PostgreSQL returns a ``date``; SQLite returns ISO text (``YYYY-MM-DD``) that the caller
    parses. Weeks start on Monday on both.
    """

    inherit_cache = False  # the granularity changes the SQL; do not reuse compiled forms
    name = "date_trunc"

    def __init__(self, granularity: str, expr: Any) -> None:
        if granularity not in GRANULARITIES:
            raise ValueError(
                f"invalid granularity {granularity!r} (use {', '.join(GRANULARITIES)})"
            )
        self.granularity = granularity
        super().__init__(expr)


@compiles(date_trunc, "postgresql")
def _date_trunc_pg(element: date_trunc, compiler: Any, **kw: Any) -> str:
    (expr,) = element.clauses
    # granularity is validated against GRANULARITIES, so it is safe to render as a literal
    return f"CAST(date_trunc('{element.granularity}', {compiler.process(expr, **kw)}) AS DATE)"


@compiles(date_trunc, "sqlite")
def _date_trunc_sqlite(element: date_trunc, compiler: Any, **kw: Any) -> str:
    (expr,) = element.clauses
    value = compiler.process(expr, **kw)
    match element.granularity:
        case "day":
            return f"date({value})"
        case "week":
            return f"date({value}, '-6 days', 'weekday 1')"
        case "month":
            return f"strftime('%Y-%m-01', {value})"
        case "quarter":
            return (
                f"printf('%s-%02d-01', strftime('%Y', {value}),"
                f" ((CAST(strftime('%m', {value}) AS INTEGER) - 1) / 3) * 3 + 1)"
            )
        case _:
            return f"strftime('%Y-01-01', {value})"


class in_ids(ColumnElement[bool]):
    """``column IN (ids)`` for many integer ids, with one bind parameter where possible.

    PostgreSQL renders ``column = ANY(CAST(:ids AS INTEGER[]))`` with one parameter, so 10,000
    ids cost one parameter instead of 10,000 (much cheaper to compile and to send). The
    parameter is sent untyped and *typed by the cast*, so the server sees an ``integer[]``
    value it can hash: a sequential scan then probes a hash of the ids per row. Typing it as
    text first (``CAST(:ids::VARCHAR AS INTEGER[])``) makes the array a run-time conversion
    that is searched linearly per row: 7 s for 10,000 ids over 10,000 rows wherever the planner
    picks a sequential scan, against about 10 ms (ARCHITECTURE §12). Other databases render a
    regular expanding ``IN``.
    """

    inherit_cache = False
    type = sa.Boolean()

    def __init__(self, column: Any, ids: Any) -> None:
        self.column = column
        self.ids = [int(i) for i in ids]


@compiles(in_ids)
def _in_ids_default(element: in_ids, compiler: Any, **kw: Any) -> str:
    if not element.ids:
        return compiler.process(sa.false(), **kw)
    return compiler.process(element.column.in_(element.ids), **kw)


@compiles(in_ids, "postgresql")
def _in_ids_pg(element: in_ids, compiler: Any, **kw: Any) -> str:
    if not element.ids:
        return compiler.process(sa.false(), **kw)
    # one parameter "{1,2,3}": the ids are ints, and sending them as an array literal avoids
    # per-element work in the driver. NullType renders no bind cast (a String would add
    # ::VARCHAR), and psycopg sends a str untyped, so the cast gives it its integer[] type.
    literal = "{" + ",".join(map(str, element.ids)) + "}"
    array = sa.cast(sa.bindparam(None, literal, type_=NullType()), ARRAY(sa.Integer()))
    return compiler.process(element.column == sa.any_(array), **kw)


def sync_id_sequence(cr: Any, table: sa.Table) -> None:
    """After rows were inserted with explicit ids, make new ids continue after the largest.

    PostgreSQL keeps a separate sequence for ``SERIAL`` columns; SQLite derives new ids from the
    largest one, so nothing is needed there.
    """
    if cr.dialect != "postgresql":
        return
    largest = sa.select(sa.func.max(table.c.id)).scalar_subquery()
    sequence = sa.func.pg_get_serial_sequence(table.name, "id")
    cr.execute(sa.select(sa.func.setval(sequence, sa.func.greatest(largest, 1))))
