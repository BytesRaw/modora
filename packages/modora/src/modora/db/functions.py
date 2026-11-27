# SPDX-License-Identifier: Apache-2.0
"""SQL functions whose syntax differs per database, compiled per dialect.

The ORM uses these constructs instead of branching on the database type.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.functions import FunctionElement

__all__ = ["GRANULARITIES", "date_trunc"]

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
