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
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY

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
    """The SQL expression of :func:`normalize` (same rules on both databases)."""
    if kind == "email":
        return sa.func.lower(sa.func.trim(column))
    expr = column if kind == "phone" else sa.func.lower(column)
    for junk in _PHONE_JUNK if kind == "phone" else _NAME_JUNK:
        expr = sa.func.replace(expr, junk, "")
    return expr


def has_trigrams(model: BaseModel) -> bool:
    """Whether name similarity can use ``pg_trgm`` here: PostgreSQL, with the extension
    visible on the connection's search path. When it is missing, creating it is tried (it
    needs a role allowed to); the answer is kept per process once the extension exists or
    cannot be created, and per transaction when this transaction created it (it may roll
    back)."""
    cr = model.env.cr
    if cr.dialect != "postgresql":
        return False
    cache = model.env.registry.cache
    found = cache.get(_TRGM)
    if found is not None:
        return bool(found)
    local = model.env.transaction.access_cache
    if (_TRGM,) in local:
        return bool(local[(_TRGM,)])
    query = sa.text("SELECT to_regprocedure('similarity(text, text)') IS NOT NULL")
    if cr.execute(query).scalar():
        cache[_TRGM] = True
        return True
    try:
        with cr.savepoint(flush=False):
            cr.execute(sa.text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
    except Exception:  # no right to create it: fall back to normalised keys
        cache[_TRGM] = False
        return False
    local[(_TRGM,)] = found = bool(cr.execute(query).scalar())
    return found


def _similar(cr: Any, column: Any, mine: list[tuple[int, str]]) -> set[tuple[int, int]]:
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
    similarity = sa.func.similarity(column, source.c.name)
    stmt = sa.select(source.c.id, table.c.id.label("other")).join(
        table,
        sa.and_(table.c.id != source.c.id, column.op("%")(source.c.name),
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
        if kind == "name" and has_trigrams(model):
            for name in names:
                mine = [
                    (id_, row[name]) for id_, row in values.items() if normalize(kind, row[name])
                ]
                if mine:
                    pairs |= _similar(cr, table.c[name], mine)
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
