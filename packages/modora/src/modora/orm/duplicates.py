# SPDX-License-Identifier: Apache-2.0
"""Finding duplicate records (P11.13).

A model declares the fields that identify its records and how to compare them::

    _duplicate_keys = {"email": "email", "phone": "phone", "name": "name"}

* ``email``: the same address, ignoring case and surrounding spaces;
* ``phone``: the same number once spaces, dashes, dots, slashes and brackets are removed
  (numbers stored in E.164 compare as they are);
* ``name``: on PostgreSQL with the ``pg_trgm`` extension, names whose trigram similarity is at
  least :data:`NAME_SIMILARITY`; elsewhere the same name once lowercased and stripped of
  everything but letters and digits.

:func:`find_duplicates` takes a whole recordset and runs one query per key, whatever its size.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY

from modora.orm.search_index import trigram_schema

if TYPE_CHECKING:
    from modora.orm.models import BaseModel

KINDS = ("email", "phone", "name")
NAME_SIMILARITY = 0.6
_PHONE_JUNK = (" ", "-", ".", "/", "(", ")")
_NAME_JUNK = (" ", ".", ",", "-", "&", "'", "/", "(", ")")
_TRGM = "duplicates.pg_trgm"


def normalize(kind: str, value: Any) -> str | None:
    """The key of ``value`` as the database computes it (None for an empty value)."""
    if not value or not isinstance(value, str):
        return None
    if kind == "email":
        key = value.strip().lower()
    elif kind == "phone":
        key = value
        for junk in _PHONE_JUNK:
            key = key.replace(junk, "")
    else:
        key = value.lower()
        for junk in _NAME_JUNK:
            key = key.replace(junk, "")
    return key or None


def _sql_key(kind: str, column: Any) -> Any:
    """The SQL expression of :func:`normalize` (same rules on both databases). Its texts are
    constants, not parameters: it is also what the index of a key is on (:func:`key_index`),
    and a database only uses that index for the same expression."""
    if kind == "email":
        return sa.func.lower(sa.func.trim(column))
    expr = column if kind == "phone" else sa.func.lower(column)
    for junk in _PHONE_JUNK if kind == "phone" else _NAME_JUNK:
        constant = sa.text("'" + junk.replace("'", "''") + "'")  # one of the marks above
        expr = sa.func.replace(expr, constant, sa.text("''"))
    return expr


INDEXED = ("email", "phone")
"""The kinds whose keys are indexed (names have their trigrams)."""


def key_index(name: str, kind: str, column: Any) -> sa.Index:
    """The index on the keys of ``column`` (made with the model's table)."""
    return sa.Index(name, _sql_key(kind, column))


def records_by_key(model: BaseModel, kind: str, values: Iterable[Any]) -> dict[str, list[int]]:
    """``{key: ids}`` of the records of ``model`` with one of ``values`` in a field of
    ``_duplicate_keys`` of that ``kind``, whoever may see them, active ones first, else in the
    order they were made. One query, answered by the index of the keys."""
    wanted = sorted({key for value in values if (key := normalize(kind, value))})
    names = [name for name, its in model._duplicate_keys.items() if its == kind]
    if not wanted or not names:
        return {}
    model.flush_model(names)
    table = model._sa_table
    exprs = [_sql_key(kind, table.c[name]) for name in names]
    stmt = sa.select(table.c.id, *(expr.label(f"k{i}") for i, expr in enumerate(exprs)))
    stmt = stmt.where(sa.or_(*(expr.in_(wanted) for expr in exprs)))
    order = [table.c.active.desc(), table.c.id] if "active" in table.c else [table.c.id]
    keys = set(wanted)
    found: dict[str, list[int]] = defaultdict(list)
    for row in model.env.cr.execute(stmt.order_by(*order)).all():
        for key in dict.fromkeys(row[1:]):
            if key in keys:
                found[key].append(row.id)
    return dict(found)


def has_trigrams(model: BaseModel) -> str | None:
    """The schema of the ``pg_trgm`` extension name similarity uses here; ``None`` on SQLite
    and where it is missing and may not be created. The answer is kept per process, but per
    transaction when this one created the extension (it may roll back)."""
    cr = model.env.cr
    if cr.dialect != "postgresql":
        return None
    cache = model.env.registry.cache
    if _TRGM in cache:
        return cache[_TRGM]
    local = model.env.transaction.access_cache
    if (_TRGM,) not in local:
        there = cr.execute(sa.text("SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'")).scalar()
        schema = trigram_schema(cr)
        if there or schema is None:
            cache[_TRGM] = schema
            return schema
        local[(_TRGM,)] = schema
    return local[(_TRGM,)]


def _similar(
    cr: Any, schema: str, column: Any, mine: list[tuple[int, str]]
) -> set[tuple[int, int]]:
    """Pairs ``(id, other id)`` of records with a similar ``column`` (``pg_trgm``)."""
    ids = [id_ for id_, _ in mine]
    names = [name for _, name in mine]
    source = (
        sa.func.unnest(
            sa.cast(sa.bindparam("ids", ids, type_=ARRAY(sa.Integer)), ARRAY(sa.Integer)),
            sa.cast(sa.bindparam("names", names, type_=ARRAY(sa.String)), ARRAY(sa.String)),
        )
        .table_valued("id", "name")
        .render_derived(name="mine")
    )
    table = column.table
    similarity = getattr(sa.func, schema).similarity(column, source.c.name)
    operator = f"OPERATOR({cr.connection.dialect.identifier_preparer.quote(schema)}.%)"
    stmt = sa.select(source.c.id, table.c.id.label("other")).join(
        table,
        sa.and_(table.c.id != source.c.id, column.op(operator)(source.c.name),
                similarity >= NAME_SIMILARITY),
    )  # fmt: skip
    return {(row.id, row.other) for row in cr.execute(stmt).all()}


def find_duplicates(records: BaseModel) -> dict[int, dict[int, list[str]]]:
    """``{record id: {duplicate id: [kinds that match]}}`` (``email``, ``phone``, ``name``)
    for every record of ``records`` that has duplicates the user may see (other records of the
    batch included). The columns of one kind compare with each other (a phone number found as
    another contact's mobile number)."""
    keys: dict[str, str] = dict(getattr(records, "_duplicate_keys", None) or {})
    if not keys or not records:
        return {}
    model = records.browse()
    records.flush_model(list(keys))
    table = model._sa_table
    cr = model.env.cr
    values = {row["id"]: row for row in records.read(list(keys))}
    by_kind: dict[str, list[str]] = {}
    for name, kind in keys.items():
        if kind not in KINDS:
            raise ValueError(f"{model._name}._duplicate_keys: unknown kind {kind!r}")
        by_kind.setdefault(kind, []).append(name)
    found: dict[int, dict[int, list[str]]] = defaultdict(lambda: defaultdict(list))
    for kind, names in by_kind.items():  # one query per kind: its columns compare together
        pairs: set[tuple[int, int]] = set()
        if kind == "name" and (schema := has_trigrams(model)):
            for name in names:
                mine = [
                    (id_, row[name]) for id_, row in values.items() if normalize(kind, row[name])
                ]
                if mine:
                    pairs |= _similar(cr, schema, table.c[name], mine)
        else:
            by_key: dict[str, set[int]] = defaultdict(set)
            for id_, row in values.items():
                for name in names:
                    key = normalize(kind, row[name])
                    if key:
                        by_key[key].add(id_)
            if not by_key:
                continue
            wanted = sorted(by_key)
            exprs = [_sql_key(kind, table.c[name]) for name in names]
            stmt = sa.select(
                table.c.id, *[expr.label(f"k{i}") for i, expr in enumerate(exprs)]
            ).where(sa.or_(*[expr.in_(wanted) for expr in exprs]))
            for row in cr.execute(stmt).all():
                for i in range(len(exprs)):
                    pairs |= {(id_, row.id) for id_ in by_key.get(row[i + 1], ()) if id_ != row.id}
        for id_, other in pairs:
            found[id_][other].append(kind)
    if not found:
        return {}
    # only records the user sees (record rules, archived records left out)
    visible = set(model.search([("id", "in", sorted({o for d in found.values() for o in d}))]).ids)
    return {
        id_: {other: reasons for other, reasons in sorted(dups.items()) if other in visible}
        for id_, dups in found.items()
        if any(other in visible for other in dups)
    }
