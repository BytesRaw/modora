# SPDX-License-Identifier: Apache-2.0
"""DB-built JSON for list reads (the fast path of ``search_read`` over RPC and REST).

For a ``search_read`` whose fields are all plain stored columns, :func:`search_read_json`
compiles one query that returns the whole result as JSON text, built by the database
(``json_group_array`` on SQLite, ``json_agg`` on PostgreSQL), so no Python objects are made
per row. The output parses to exactly what ``search_read`` returns: ``id`` first, then the
fields in the order asked, NULL numbers as ``0``, NULL booleans as ``false``, dates and
datetimes in ISO format, Many2one values as ids.

Floats must survive the trip exactly. SQLite releases before 3.51 write JSON floats with 15
significant digits (``0.333333333333333``), and SQLite builds without an extended
``long double`` (Windows) also convert magnitudes below 1e-80 or above 1e115 inexactly. So
the first use on a registry probes the database with awkward values and picks a *float
mode*:

* ``"native"``: floats are embedded as the database writes them;
* ``"printf"`` (SQLite): as ``printf('%!.17g')`` text, which round-trips;
* ``"bounded"`` (SQLite): ``printf`` too, but exact only for magnitudes in
  [1e-80, 1e115]; the query also reports whether a value falls outside, and then the read
  takes the regular path;
* ``None``: reads with float fields always take the regular path.

The fast path is skipped (``None`` is returned) when a field is computed without storage,
relational to many, binary, restricted by ``groups``/``private`` (unless superuser), or when
a module overrides ``search_read``, ``search_fetch``, ``search`` or ``read`` of the model, so
the result never differs from the regular path. Access rules apply through the search.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa

from modora.orm.domains import Query
from modora.tools import json as fast_json

if TYPE_CHECKING:
    from modora.orm.fields import Field
    from modora.orm.models import BaseModel

__all__ = ["JsonRows", "float_mode", "search_read_json"]

ELIGIBLE_TYPES = frozenset(
    {
        "char", "text", "html", "selection", "integer", "float", "monetary", "boolean",
        "date", "datetime", "many2one", "json",
    }
)  # fmt: skip
_MAX_FLOAT = sa.literal(1.7976931348623157e308, sa.Float(53))
MAX_FIELDS = 50  # json_build_object takes at most 100 arguments on PostgreSQL
_METHODS = ("search_read", "search_fetch", "search", "read")
_ENABLED = {"sqlite": True, "postgresql": True}
"""Dialects where the fast path is used (both measured faster, ARCHITECTURE §12)."""
_FLOAT_MODE = "json_read.float_mode"  # registry cache key, see float_mode()
_SAFE_LOW, _SAFE_HIGH = 1e-80, 1e115  # where "bounded" conversions are exact
_EXTREME_PROBES = (1e300, 1.7976931348623157e308, 5e-324, 1e-310, 1e-100, 1e120)
_PROBES = (
    1 / 3, 2 / 3, 0.1 + 0.2, 0.1, -2.5, 1e-7, 123456789.123456789, 9007199254740993.0,
    1e22, 7.609624449125756e18, 4.3276706790505334e-79, 9.999999999999999e114,
    1e-80, 1e115, 0.07, 19.99, 1234.5678, -0.000123,
)  # fmt: skip


@dataclass(frozen=True, slots=True)
class JsonRows:
    data: bytes
    """The JSON array of records."""
    length: int
    """How many records it holds."""


def _overridden(model: BaseModel) -> bool:
    from modora.orm.models import BaseModel

    cls = type(model)
    return any(getattr(cls, name) is not getattr(BaseModel, name) for name in _METHODS)


def _float_value(column: Any, mode: str) -> Any:
    if mode in ("printf", "bounded"):
        return sa.func.json(sa.func.printf("%!.17g", column))
    return column


def float_mode(env: Any) -> str | None:
    """How this registry's database embeds floats exactly in DB-built JSON: ``"native"``,
    ``"printf"``, ``"bounded"`` (see the module docstring) or ``None`` (it cannot)."""
    cache = env.registry.cache
    if _FLOAT_MODE not in cache:
        cache[_FLOAT_MODE] = _probe_float_mode(env.cr)
    return cache[_FLOAT_MODE]


def _round_trips(cr: Any, mode: str, values: tuple[float, ...]) -> bool:
    binds = [sa.bindparam(f"p{i}", v, type_=sa.Float(53)) for i, v in enumerate(values)]
    rendered = [_float_value(bind, mode) for bind in binds]
    if cr.dialect == "sqlite":
        array: Any = sa.func.json_array(*rendered)
    else:
        array = sa.cast(sa.func.json_build_array(*rendered), sa.Text)
    try:
        return fast_json.loads(cr.execute(sa.select(array)).scalar_one()) == list(values)
    except ValueError:  # e.g. the largest float rounded up to an infinity
        return False


def _probe_float_mode(cr: Any) -> str | None:
    every = _PROBES + _EXTREME_PROBES
    if _round_trips(cr, "native", every):
        return "native"
    if cr.dialect != "sqlite":
        return None
    if _round_trips(cr, "printf", every):
        return "printf"
    if _round_trips(cr, "bounded", _PROBES):
        return "bounded"
    return None


def _out_of_bounds(column: Any) -> Any:
    """True for finite, non-zero values a "bounded" conversion may get wrong."""
    magnitude = sa.func.abs(column)
    return sa.and_(
        column != 0,
        magnitude <= _MAX_FLOAT,
        sa.or_(magnitude < _SAFE_LOW, magnitude > _SAFE_HIGH),
    )


def _expression(field: Field[Any], column: Any, dialect: str, floats: str | None) -> Any:
    kind = field.type
    if kind == "integer":
        return sa.func.coalesce(column, 0)
    if kind in ("float", "monetary"):
        assert floats is not None
        # NULL reads as 0; infinities have no JSON form (the encoder writes null)
        return sa.case(
            (column.is_(None), 0.0),
            (sa.func.abs(column) <= _MAX_FLOAT, _float_value(column, floats)),
            else_=sa.null(),
        )
    if kind == "boolean":
        if dialect == "sqlite":
            return sa.case((column, sa.func.json("true")), else_=sa.func.json("false"))
        return sa.func.coalesce(column, sa.false())
    if kind == "datetime":
        if dialect == "sqlite":
            # stored as 'YYYY-MM-DD HH:MM:SS.ffffff'; Python's isoformat drops zero microseconds
            text = sa.func.replace(column, " ", "T")
            return sa.case(
                (sa.func.substr(column, 21).in_(["", "000000"]), sa.func.substr(text, 1, 19)),
                else_=text,
            )
        whole = sa.func.to_char(column, 'YYYY-MM-DD"T"HH24:MI:SS')
        return sa.case(
            (sa.func.date_trunc("second", column) == column, whole),
            else_=sa.func.to_char(column, 'YYYY-MM-DD"T"HH24:MI:SS.US'),
        )
    if kind == "json" and dialect == "sqlite":
        return sa.func.json(column)
    return column


def search_read_json(
    model: BaseModel,
    domain: Any = None,
    fields: Any = None,
    offset: int = 0,
    limit: int | None = None,
    order: str | None = None,
) -> JsonRows | None:
    """``model.search_read(...)`` as JSON bytes, or ``None`` when the fast path does not apply."""
    env = model.env
    dialect = env.cr.dialect
    if not _ENABLED.get(dialect) or not fields or _overridden(model):
        return None
    if not isinstance(fields, list | tuple) or not all(isinstance(n, str) for n in fields):
        return None
    names = list(dict.fromkeys(name for name in fields if name != "id"))
    if len(names) >= MAX_FIELDS:
        return None
    selected: list[Field[Any]] = []
    for name in names:
        field = model._fields.get(name)
        if field is None:
            return None  # the regular path reports the error
        if (
            not field.column
            or field.type not in ELIGIBLE_TYPES
            or field.translate
            or field.per_company
        ):
            return None
        if (field.groups or field.private) and not env.su:
            return None
        selected.append(field)
    if not isinstance(offset, int) or (limit is not None and not isinstance(limit, int)):
        return None
    floats = None
    if any(field.type in ("float", "monetary") for field in selected):
        floats = float_mode(env)
        if floats is None:
            return None

    model.check_access("read")
    env.flush_all()
    query = Query(model)
    table = query.table
    node = model._search_node(domain)
    row_number = sa.func.row_number().over(order_by=query.order_by(order)).label("_rn")
    columns = [table.c.id, *(table.c[f.name] for f in selected), row_number]
    inner = query.select(columns, node, order, limit, offset).subquery("rows")
    pairs: list[Any] = [sa.literal("id"), inner.c.id]
    for field in selected:
        pairs += [
            sa.literal(field.name),
            _expression(field, inner.c[field.name], dialect, floats),
        ]
    if dialect == "sqlite":
        array = sa.func.json_group_array(sa.func.json_object(*pairs)).aggregate_order_by(
            inner.c._rn
        )
    else:
        array = sa.cast(
            sa.func.json_agg(sa.func.json_build_object(*pairs)).aggregate_order_by(inner.c._rn),
            sa.Text,
        )
    outputs: list[Any] = [array, sa.func.count()]
    if floats == "bounded":
        columns_ = [inner.c[f.name] for f in selected if f.type in ("float", "monetary")]
        unsafe = sa.or_(*(_out_of_bounds(column) for column in columns_))
        outputs.append(sa.func.max(sa.case((unsafe, 1), else_=0)))
    row: Any = env.cr.execute(sa.select(*outputs).select_from(inner)).one()
    if floats == "bounded" and row[2]:
        return None  # a value the database cannot write exactly: use the regular path
    return JsonRows((row[0] or "[]").encode(), int(row[1]))
