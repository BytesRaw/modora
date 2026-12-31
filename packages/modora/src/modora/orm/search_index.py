# SPDX-License-Identifier: Apache-2.0
"""The search index of a model (P13.8): any part of a few text columns, found fast.

A model names the columns it is found by::

    _search_fields = ("name", "email", "phone")

and :class:`~modora.orm.domains.Matches` finds its records by the words of a text, each being
part of one of those columns. The database keeps the index, so it is right after every flush,
also for rows written by SQL:

* PostgreSQL: a trigram (``pg_trgm``) GIN index on the columns joined with spaces. Without the
  extension, and the right to create it, searches read the table;
* SQLite: an FTS5 table with the ``trigram`` tokenizer, filled by triggers.

A trigram index serves words of :data:`MIN_WORD` letters or more; shorter ones only narrow
what the longer ones find. How a word begins (``begins``) is found by fewer letters too, on
PostgreSQL by the index.
"""

from __future__ import annotations

import logging
import zlib
from collections.abc import Iterable
from typing import Any

import sqlalchemy as sa

from modora.db import Cursor
from modora.db import errors as db_errors

__all__ = ["INFO", "MIN_WORD", "drop_search", "matches", "sync_search", "trigram_schema"]

_logger = logging.getLogger(__name__)

INFO = "search_fields"
"""Key of ``Table.info`` holding the columns of the search index."""
MIN_WORD = 3


def _quote(cr: Cursor, name: str) -> str:
    return cr.connection.dialect.identifier_preparer.quote(name)


def _suffix(columns: tuple[str, ...]) -> str:
    """Names the index after its columns, so another choice of columns makes a new one."""
    return f"{zlib.crc32(','.join(columns).encode()):08x}"


def _index_name(table: str, columns: tuple[str, ...]) -> str:
    return f"{table[:44]}__search_{_suffix(columns)}"


def _text(source: Any, columns: tuple[str, ...]) -> Any:
    """The searched text: the columns joined with spaces, exactly as the index has it."""
    # literals, not parameters: PostgreSQL matches the expression with that of the index
    expr = sa.func.coalesce(source.c[columns[0]], sa.literal_column("''"))
    for name in columns[1:]:
        expr = expr.op("||")(sa.literal_column("' '"))
        expr = expr.op("||")(sa.func.coalesce(source.c[name], sa.literal_column("''")))
    return expr


def _text_sql(cr: Cursor, columns: tuple[str, ...], prefix: str = "") -> str:
    """:func:`_text` as SQL for DDL (identifiers only)."""
    parts = [f"coalesce({prefix}{_quote(cr, name)}, '')" for name in columns]
    return " || ' ' || ".join(parts)


def matches(
    source: Any, table: sa.Table, words: tuple[str, ...], dialect: str, begins: bool = False
) -> Any:
    """The condition that the searched text of ``source`` (``table`` or an alias of it) holds
    every word, whatever the case; ``begins``: as the beginning of one of its words."""
    columns: tuple[str, ...] = table.info[INFO]
    conditions: list[Any] = []
    indexed = [word for word in words if len(word) >= MIN_WORD] if dialect == "sqlite" else []
    if indexed:
        fts = sa.table(f"{table.name}__search", sa.column("rowid"))
        phrases = " ".join('"' + word.replace('"', '""') + '"' for word in indexed)
        name = sa.literal_column(f'"{fts.name}"')
        found = sa.select(fts.c.rowid).where(name.op("MATCH")(sa.literal(phrases, sa.String)))
        conditions.append(source.c.id.in_(found))
    text = _text(source, columns)
    for word in words:
        escaped = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        if begins:
            starts = (f"{escaped}%", f"% {escaped}%")
            conditions.append(sa.or_(*(text.ilike(start, escape="\\") for start in starts)))
        elif word not in indexed:
            conditions.append(text.ilike(f"%{escaped}%", escape="\\"))
    return sa.and_(sa.true(), *conditions)


# ================================================================ schema
def sync_search(cr: Cursor, tables: Iterable[sa.Table]) -> None:
    """Create, change or drop the search indexes of ``tables`` to match their declarations."""
    present = _present(cr)
    for table in tables:
        columns: tuple[str, ...] | None = table.info.get(INFO)
        found = present.get(table.name, {})
        if cr.dialect == "postgresql":
            _sync_postgresql(cr, table, columns, set(found))
        elif found != _sqlite_wanted(cr, table, columns):
            _sync_sqlite(cr, table, columns)


def _present(cr: Cursor) -> dict[str, dict[str, str]]:
    """``{table: {name: SQL}}`` of the search indexes the database has: the indexes of
    PostgreSQL, the FTS tables and triggers of SQLite."""
    if cr.dialect == "postgresql":
        query = (
            "SELECT tablename, indexname, indexdef FROM pg_indexes"
            " WHERE schemaname = current_schema() AND indexname ~ '__search_[0-9a-f]{8}$'"
        )
    else:
        query = (
            "SELECT CASE type WHEN 'trigger' THEN tbl_name"
            " ELSE substr(name, 1, length(name) - 8) END, name, sql FROM sqlite_master"
            " WHERE (type = 'table' AND substr(name, -8) = '__search')"
            " OR (type = 'trigger' AND instr(name, '__search_') > 0)"
        )
    present: dict[str, dict[str, str]] = {}
    for found in cr.execute(sa.text(query)).all():
        table, name, definition = tuple(found)
        present.setdefault(table, {})[name] = definition
    return present


def _sync_postgresql(
    cr: Cursor, table: sa.Table, columns: tuple[str, ...] | None, existing: set[str]
) -> None:
    wanted = _index_name(table.name, columns) if columns else None
    for name in existing - {wanted}:
        cr.execute(sa.text(f"DROP INDEX {_quote(cr, name)}"))
    if not columns or not wanted or wanted in existing:
        return
    schema = trigram_schema(cr)
    if schema is None:
        _logger.warning(
            "%s: no search index, searches read the table (the pg_trgm extension is missing"
            " and this role may not create it)",
            table.name,
        )
        return
    cr.execute(
        sa.text(
            f"CREATE INDEX {_quote(cr, wanted)} ON {_quote(cr, table.name)} USING gin"
            f" (({_text_sql(cr, columns)}) {_quote(cr, schema)}.gin_trgm_ops)"
        )
    )
    # without statistics of the expression, the planner reads the table for rare words
    cr.execute(sa.text(f"ANALYZE {_quote(cr, table.name)}"))


def trigram_schema(cr: Cursor) -> str | None:
    """The schema ``pg_trgm`` is installed in, after trying to install it; None without it.

    A database has the extension once, for all of its schemas: it goes to ``public`` when it
    may, since dropping the schema it is in takes the indexes of every other one with it."""
    query = sa.text(
        "SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace"
        " WHERE e.extname = 'pg_trgm'"
    )
    found = cr.execute(query).scalar()
    for where in (" WITH SCHEMA public", ""):
        if found is None:
            try:
                with cr.savepoint(flush=False):
                    cr.execute(sa.text(f"CREATE EXTENSION IF NOT EXISTS pg_trgm{where}"))
            except db_errors.DatabaseError:  # no right to, or another session just did
                pass
            found = cr.execute(query).scalar()
    if found is None:
        # made by another session since this transaction began: its snapshot does not show the
        # row, but names are looked up in the catalog as it is now
        visible = sa.text("SELECT to_regprocedure('public.similarity(text, text)') IS NOT NULL")
        found = "public" if cr.execute(visible).scalar() else None
    return found


def _sqlite_wanted(cr: Cursor, table: sa.Table, columns: tuple[str, ...] | None) -> dict[str, str]:
    """``{name: SQL}`` of the FTS table and the triggers that keep it."""
    if not columns:
        return {}
    name = f"{table.name}__search"
    source, target = _quote(cr, table.name), _quote(cr, name)
    text = _text_sql(cr, columns, "NEW.")
    changed = ", ".join(_quote(cr, column) for column in columns)
    # identifiers only, quoted by the dialect: no values are interpolated
    insert = f"INSERT INTO {target} (rowid, body) VALUES (NEW.id, {text})"  # noqa: S608
    update = f"UPDATE {target} SET body = {text} WHERE rowid = NEW.id"  # noqa: S608
    delete = f"DELETE FROM {target} WHERE rowid = OLD.id"  # noqa: S608
    triggers = {
        "insert": f"AFTER INSERT ON {source} BEGIN {insert}; END",
        "update": f"AFTER UPDATE OF {changed} ON {source} BEGIN {update}; END",
        "delete": f"AFTER DELETE ON {source} BEGIN {delete}; END",
    }
    return {name: f"CREATE VIRTUAL TABLE {target} USING fts5(body, tokenize = 'trigram')"} | {
        f"{name}_{key}": f"CREATE TRIGGER {_quote(cr, f'{name}_{key}')} {sql}"
        for key, sql in triggers.items()
    }


def _sync_sqlite(cr: Cursor, table: sa.Table, columns: tuple[str, ...] | None) -> None:
    drop_search(cr, table.name)
    for statement in _sqlite_wanted(cr, table, columns).values():
        cr.execute(sa.text(statement))
    if columns:
        fill = (
            f"INSERT INTO {_quote(cr, f'{table.name}__search')} (rowid, body)"  # noqa: S608
            f" SELECT id, {_text_sql(cr, columns)} FROM {_quote(cr, table.name)}"
        )
        cr.execute(sa.text(fill))


def drop_search(cr: Cursor, table_name: str) -> None:
    """Drop the FTS table and triggers of a table (SQLite; PostgreSQL drops an index with its
    table or column)."""
    if cr.dialect != "sqlite":
        return
    name = f"{table_name}__search"
    for key in ("insert", "update", "delete"):
        cr.execute(sa.text(f"DROP TRIGGER IF EXISTS {_quote(cr, f'{name}_{key}')}"))
    cr.execute(sa.text(f"DROP TABLE IF EXISTS {_quote(cr, name)}"))
