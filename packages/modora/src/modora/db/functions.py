# SPDX-License-Identifier: Apache-2.0
"""SQL functions whose syntax differs per database, compiled per dialect.

The ORM uses these constructs instead of branching on the database type.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, ClassVar

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.expression import ColumnElement
from sqlalchemy.sql.functions import FunctionElement
from sqlalchemy.sql.visitors import InternalTraversal
from sqlalchemy.types import NullType, TypeDecorator

from modora.tools import timezones

__all__ = ["GRANULARITIES", "date_trunc", "in_ids", "local_time", "sync_id_sequence"]

GRANULARITIES = ("day", "week", "month", "quarter", "year")


class date_trunc(FunctionElement[Any]):
    """Start of the ``granularity`` period containing a date/datetime value, as a date.

    PostgreSQL returns a ``date``; SQLite returns ISO text (``YYYY-MM-DD``) that the caller
    parses. Weeks start on Monday on both.
    """

    inherit_cache = True
    name = "date_trunc"
    # the granularity changes the SQL, so it is part of the cache key
    _traverse_internals: ClassVar[list[tuple[str, Any]]] = [
        *FunctionElement._traverse_internals,
        ("granularity", InternalTraversal.dp_string),
    ]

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
            return (  # printf makes a text of NULL too
                f"CASE WHEN {value} IS NOT NULL THEN printf('%s-%02d-01', strftime('%Y', {value}),"
                f" ((CAST(strftime('%m', {value}) AS INTEGER) - 1) / 3) * 3 + 1) END"
            )
        case _:
            return f"strftime('%Y-01-01', {value})"


_ZONE = re.compile(r"[A-Za-z0-9_+\-]+(/[A-Za-z0-9_+\-]+)*")
SQLITE_LOCAL_TIME = "modora_local_time"


class local_time(FunctionElement[Any]):
    """A datetime stored in UTC as the clock shows it in the time zone ``zone``."""

    inherit_cache = True
    name = "local_time"
    _traverse_internals: ClassVar[list[tuple[str, Any]]] = [
        *FunctionElement._traverse_internals,
        ("zone", InternalTraversal.dp_string),
    ]

    def __init__(self, zone: str, expr: Any) -> None:
        # part of the SQL text, not a parameter: PostgreSQL takes an expression with parameters
        # in SELECT and in GROUP BY for two different ones
        if not _ZONE.fullmatch(zone):
            raise ValueError(f"invalid time zone {zone!r}")
        self.zone = zone
        super().__init__(expr)


@compiles(local_time, "postgresql")
def _local_time_pg(element: local_time, compiler: Any, **kw: Any) -> str:
    (expr,) = element.clauses
    return f"timezone('{element.zone}', timezone('UTC', {compiler.process(expr, **kw)}))"


@compiles(local_time, "sqlite")
def _local_time_sqlite(element: local_time, compiler: Any, **kw: Any) -> str:
    (expr,) = element.clauses
    return f"{SQLITE_LOCAL_TIME}({compiler.process(expr, **kw)}, '{element.zone}')"


def sqlite_local_time(value: str | None, zone: str) -> str | None:
    """:class:`local_time` on SQLite, which knows no time zones (a function of each
    connection)."""
    if value is None:
        return None
    moment = timezones.to_local(datetime.fromisoformat(value), timezones.zone(zone))
    return moment.isoformat(sep=" ")


class _IdArrayText(TypeDecorator[list[int]]):
    """A list of ids sent as one PostgreSQL array literal ``"{1,2,3}"``, untyped: NullType
    renders no bind cast (a String would add ``::VARCHAR``), so the ``CAST`` around the
    parameter gives it its ``integer[]`` type."""

    impl = NullType
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Any) -> str:
        return "{" + ",".join(map(str, value)) + "}"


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

    The ids are bind parameters, not part of the SQL text, so statements using it are compiled
    once and taken from SQLAlchemy's statement cache afterwards (compiling a read by ids each
    time cost about 1 ms).
    """

    inherit_cache = True
    type = sa.Boolean()
    _traverse_internals: ClassVar[list[tuple[str, Any]]] = [
        ("column", InternalTraversal.dp_clauseelement),
        ("empty", InternalTraversal.dp_boolean),
        ("array_param", InternalTraversal.dp_clauseelement),
        ("list_param", InternalTraversal.dp_clauseelement),
    ]

    def __init__(self, column: Any, ids: Any) -> None:
        self.column = column
        self.ids = [int(i) for i in ids]
        self.empty = not self.ids
        # one of the two is rendered, depending on the database
        self.array_param = sa.bindparam(None, self.ids, type_=_IdArrayText())
        self.list_param = sa.bindparam(None, self.ids, expanding=True)


@compiles(in_ids)
def _in_ids_default(element: in_ids, compiler: Any, **kw: Any) -> str:
    if element.empty:
        return compiler.process(sa.false(), **kw)
    return compiler.process(element.column.in_(element.list_param), **kw)


@compiles(in_ids, "postgresql")
def _in_ids_pg(element: in_ids, compiler: Any, **kw: Any) -> str:
    if element.empty:
        return compiler.process(sa.false(), **kw)
    array = sa.cast(element.array_param, ARRAY(sa.Integer()))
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


INSERT_PAGE = 1000
"""Rows per INSERT statement (the same on every database, so query counts match)."""


def insert_returning_ids(cr: Any, table: sa.Table, rows: list[dict[str, Any]]) -> list[int]:
    """Insert ``rows`` (dicts with the same keys) and return their ids in row order.

    PostgreSQL inserts each page with ``INSERT … SELECT … FROM unnest(:col1, :col2, …) WITH
    ORDINALITY ORDER BY ordinality``: one array parameter per column instead of one parameter
    per value, which the driver would otherwise have to parse for every page (an INSERT of
    1,000 rows of 25 columns has 25,000 placeholders; ARCHITECTURE §12). Other databases use
    a multi-row ``INSERT``. Either way ids are assigned in row order, so the sorted returned
    ids map back to the rows (``RETURNING`` order itself is unspecified).
    """
    if not rows:
        return []
    columns = sorted(rows[0])
    ids: list[int] = []
    for start in range(0, len(rows), INSERT_PAGE):
        page = rows[start : start + INSERT_PAGE]
        if cr.dialect == "postgresql" and len(page) > 1 and columns:
            arrays = [
                sa.cast(
                    sa.bindparam(
                        f"c{i}",
                        [row[name] for row in page],
                        type_=ARRAY(table.c[name].type, dimensions=1),
                    ),
                    ARRAY(table.c[name].type, dimensions=1),
                )
                for i, name in enumerate(columns)
            ]
            source = (
                sa.func.unnest(*arrays)
                .table_valued(*columns, with_ordinality="ordinality")
                .render_derived(name="rows")
            )
            select = sa.select(*[source.c[name] for name in columns]).order_by(source.c.ordinality)
            stmt = sa.insert(table).from_select(columns, select).returning(table.c.id)
            ids += sorted(cr.execute(stmt).scalars().all())
        else:
            stmt = sa.insert(table).returning(table.c.id)
            ids += sorted(cr.execute(stmt, page).scalars().all())
    return ids


def update_rows(
    cr: Any, table: sa.Table, columns: tuple[str, ...], rows: list[dict[str, Any]]
) -> None:
    """Set ``columns`` of many rows by id (each row: ``{"_id": id, column: value, …}``).

    PostgreSQL runs one ``UPDATE … FROM unnest(:ids, :col1, …)`` per page of rows: array
    parameters, so the server plans one statement instead of running it once per row (2.7 times
    faster than a pipelined ``executemany`` for 10,000 rows; ARCHITECTURE §12). Other databases
    run the statement for each row (``executemany``).
    """
    if not rows:
        return
    if cr.dialect != "postgresql" or len(rows) == 1:
        stmt = (
            sa.update(table)
            .where(table.c.id == sa.bindparam("_id"))
            .values({name: sa.bindparam(name) for name in columns})
        )
        cr.execute(stmt, rows)
        return
    for start in range(0, len(rows), INSERT_PAGE * 10):
        page = rows[start : start + INSERT_PAGE * 10]
        arrays = [sa.cast(sa.bindparam("ids", [row["_id"] for row in page], type_=ARRAY(sa.Integer())),
                          ARRAY(sa.Integer()))]  # fmt: skip
        arrays += [
            sa.cast(
                sa.bindparam(
                    f"c{i}",
                    [row[name] for row in page],
                    type_=ARRAY(table.c[name].type, dimensions=1),
                ),
                ARRAY(table.c[name].type, dimensions=1),
            )
            for i, name in enumerate(columns)
        ]
        source = (
            sa.func.unnest(*arrays).table_valued("_id", *columns).render_derived(name="changes")
        )
        stmt = (
            sa.update(table)
            .where(table.c.id == source.c["_id"])
            .values({name: source.c[name] for name in columns})
        )
        cr.execute(stmt)
