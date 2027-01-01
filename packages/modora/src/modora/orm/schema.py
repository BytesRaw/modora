# SPDX-License-Identifier: Apache-2.0
"""Schema synchronisation: make the database tables match a registry's models.

:func:`sync_schema` is idempotent. It creates missing tables, columns, foreign keys, indexes
and check constraints, and adapts changed ones:

* PostgreSQL alters columns in place (type, ``NOT NULL``, foreign keys, checks);
* guards (:mod:`modora.orm.guards`) are lifted while rows are filled or moved, and put back at
  the end;
* SQLite cannot alter columns, so a table whose nullability, foreign keys or checks changed is
  rebuilt (copy into a new table, swap), with foreign key enforcement paused during the swap.
  SQLite columns are dynamically typed, so a type change alone needs no rebuild.

:func:`drop_tables` and :func:`drop_columns` remove what an uninstalled module created.
"""

from __future__ import annotations

import logging
import re
import warnings
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy import event
from sqlalchemy import exc as sa_exc
from sqlalchemy.schema import AddConstraint, CreateColumn, CreateIndex, DropConstraint, DropIndex

from modora.db import Cursor
from modora.db import errors as db_errors
from modora.orm.guards import lift_guards, sync_guards
from modora.orm.search_index import drop_search, sync_search
from modora.tools.i18n import SOURCE_LANG

if TYPE_CHECKING:
    from modora.orm.registry import Registry

__all__ = ["drop_columns", "drop_tables", "missing_schema", "sync_schema"]

_logger = logging.getLogger(__name__)
_DDL_PREFIXES = ("CREATE", "ALTER", "DROP", "INSERT INTO _rebuild")


def _family(sa_type: Any) -> str:
    """Coarse type family, to compare declared and reflected column types."""
    if isinstance(sa_type, sa.Boolean):
        return "boolean"
    if isinstance(sa_type, sa.Integer):
        return "integer"
    if isinstance(sa_type, sa.Float):
        return "float"
    if isinstance(sa_type, sa.Numeric):
        return "numeric"
    if isinstance(sa_type, sa.DateTime):
        return "datetime"
    if isinstance(sa_type, sa.Date):
        return "date"
    if isinstance(sa_type, sa.JSON):
        return "json"
    if isinstance(sa_type, sa.LargeBinary):
        return "binary"
    if isinstance(sa_type, sa.String):
        return "string"
    name = type(sa_type).__name__.lower()
    if "json" in name:
        return "json"
    if "double" in name or "real" in name:
        return "float"
    if "bytea" in name or "blob" in name:
        return "binary"
    return name


class _Recorder:
    """Collect the DDL statements executed on a connection."""

    def __init__(self, connection: sa.Connection) -> None:
        self.connection = connection
        self.statements: list[str] = []

    def __enter__(self) -> _Recorder:
        event.listen(self.connection, "before_cursor_execute", self._record)
        return self

    def __exit__(self, *_: object) -> None:
        event.remove(self.connection, "before_cursor_execute", self._record)

    def _record(self, conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        text = " ".join(statement.split())
        if text.upper().startswith(_DDL_PREFIXES):
            self.statements.append(text)


def sync_schema(registry: Registry, cr: Cursor, *, guards: bool = True) -> list[str]:
    """Create or alter the tables of ``registry`` on ``cr``; returns the DDL that ran.
    Without ``guards`` the tables take any rows, until a sync with them."""
    if cr.transaction is not None:
        cr.transaction.flush()
    connection = cr.connection
    dialect = connection.dialect
    with _Recorder(connection) as recorder:
        inspector = sa.inspect(connection)
        existing = set(inspector.get_table_names())
        tables = list(registry.metadata.tables.values())
        missing = [table for table in tables if table.name not in existing]
        if missing:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", sa_exc.SAWarning)  # FK cycles are handled by ALTER
                registry.metadata.create_all(connection, tables=missing)
        defaults = _column_defaults(registry)
        rebuild = [
            table
            for table in tables
            if table.name in existing and _alter_table(cr, inspector, table, dialect.name, defaults)
        ]
        for table in rebuild:
            _sqlite_rebuild(cr, table, sa.inspect(cr.connection))
            for column in table.columns:
                if column.info.get("per_company"):  # converts only values still plain
                    _company_column(cr, table, column, dialect.name)
        sync_search(cr, tables)
        if guards:
            sync_guards(cr, tables)
    if recorder.statements:
        _logger.info("schema sync ran %d DDL statements", len(recorder.statements))
    return recorder.statements


def missing_schema(registry: Registry, cr: Cursor) -> list[str]:
    """What the models of ``registry`` need and the database lacks, as ``table`` or
    ``table.column`` (one query): the code is newer than the database when there is any."""
    if cr.dialect == "sqlite":
        master = sa.table("sqlite_master", sa.column("name"), sa.column("type"))
        info = sa.func.pragma_table_info(master.c.name).table_valued("name").alias("info")
        stmt = sa.select(master.c.name, info.c.name).select_from(master.join(info, sa.true()))
        stmt = stmt.where(master.c.type == "table")
    else:
        columns = sa.table("columns", sa.column("table_name"), sa.column("column_name"),
                           sa.column("table_schema"), schema="information_schema")  # fmt: skip
        stmt = sa.select(columns.c.table_name, columns.c.column_name)
        stmt = stmt.where(columns.c.table_schema == sa.func.current_schema())
    found: dict[str, set[str]] = {}
    rows: Any = cr.execute(stmt).all()
    for table_name, column_name in rows:
        found.setdefault(table_name, set()).add(column_name)
    missing: list[str] = []
    for name, table in registry.metadata.tables.items():
        if name not in found:
            missing.append(name)
        else:
            missing += [f"{name}.{c.name}" for c in table.columns if c.name not in found[name]]
    return sorted(missing)


def _column_defaults(registry: Registry) -> dict[tuple[str, str], Any]:
    """Constant defaults that existing rows get in new columns: those of required fields, and
    those of booleans, where an empty value would mean no (an ``active`` record: archived)."""
    result: dict[tuple[str, str], Any] = {}
    for model in registry.models.values():
        if model._abstract or model._virtual:
            continue
        empty = model._browse(None, (), ())  # type: ignore[arg-type]
        for field in model._fields.values():
            if (field.required or field.type == "boolean") and _has_constant(field):
                result[(model._table, field.name)] = _constant(field, empty)
    return result


def _has_constant(field: Any) -> bool:
    return bool(field.column and field.default is not None and not callable(field.default))


def _constant(field: Any, empty: Any) -> Any:
    """The constant default of ``field`` as its column holds it."""
    given = field.default
    if getattr(field, "translate", False) and not isinstance(given, dict):
        given = {SOURCE_LANG: given}  # there is no user here to have a language
    return field.convert_to_column(field.convert_to_cache(given, empty, validate=False))


def relax_columns(stored: Registry, running: Registry, cr: Cursor, *, guards: bool = True) -> None:
    """Let the required columns that ``running`` does not know, on tables it writes, be empty:
    those of modules that are switched off (``stored`` is the registry with them)."""
    relaxed = False
    for name, table in running.metadata.tables.items():
        for column in stored.metadata.tables[name].columns:
            if column.name not in table.c and not column.nullable:
                column.nullable = relaxed = True
    if relaxed:
        sync_schema(stored, cr, guards=guards)


def fill_since(registry: Registry, cr: Cursor, modules: Iterable[str], since: Any) -> None:
    """Give the records of other modules made since ``since``, while ``modules`` were off, the
    defaults of the fields these add to them. The schema sync that follows puts the guards back."""
    names = set(modules)
    lift_guards(cr)
    for model in registry.models.values():
        if model._abstract or model._virtual or model._module in names:
            continue
        added = [f for f in model._fields.values() if f.module in names and _has_constant(f)]
        table = registry.metadata.tables[model._table]
        if not added or since is None or "create_date" not in table.c:
            continue
        empty = model._browse(None, (), ())  # type: ignore[arg-type]
        for field in added:
            column = table.c[field.name]
            cr.execute(
                sa.update(table)
                .where(column.is_(None), table.c.create_date >= since)
                .values({field.name: _constant(field, empty)})
            )


def _quote(connection: sa.Connection, name: str) -> str:
    return connection.dialect.identifier_preparer.quote(name)


def _alter_table(
    cr: Cursor, inspector: Any, table: sa.Table, dialect: str, defaults: dict[tuple[str, str], Any]
) -> bool:
    """Bring an existing table up to date; returns True when SQLite needs a rebuild."""
    connection = cr.connection
    reflected = {column["name"]: column for column in inspector.get_columns(table.name)}
    needs_rebuild = False
    quoted = _quote(connection, table.name)

    for column in table.columns:
        current = reflected.get(column.name)
        if current is None:
            default = defaults.get((table.name, column.name))
            _add_column(cr, table, column, dialect, default)
            if dialect == "sqlite" and not column.nullable:  # it was added without NOT NULL
                needs_rebuild = needs_rebuild or not _has_nulls(cr, table, column.name)
            continue
        if column.primary_key:
            continue
        family, target = _family(current["type"]), _family(column.type)
        if target == "json" and family != "json" and column.info.get("per_company"):
            # a field became per_company: its values become the main company's (a Many2one
            # loses its foreign key; SQLite drops it by a rebuild, then converts the values)
            linked = [
                fk for fk in inspector.get_foreign_keys(table.name)
                if fk["constrained_columns"] == [column.name]
            ]  # fmt: skip
            if linked and dialect != "postgresql":
                needs_rebuild = True
                continue
            for fk in linked:
                if fk.get("name"):
                    _try(cr, sa.text(f"ALTER TABLE {quoted} DROP CONSTRAINT "
                                     f"{_quote(connection, fk['name'])}"))  # fmt: skip
            _company_column(cr, table, column, dialect)
        elif family == "string" and target == "json":
            # a text field became translated: its text becomes the source text
            _translate_column(cr, table, column, dialect)
        elif family != target and dialect == "postgresql":
            type_sql = column.type.compile(dialect=connection.dialect)
            name = _quote(connection, column.name)
            _try(
                cr,
                sa.text(
                    f"ALTER TABLE {quoted} ALTER COLUMN {name} TYPE {type_sql} USING {name}::{type_sql}"
                ),
            )
        if bool(current["nullable"]) != bool(column.nullable):
            if dialect == "postgresql":
                action = "DROP NOT NULL" if column.nullable else "SET NOT NULL"
                _try(
                    cr,
                    sa.text(
                        f"ALTER TABLE {quoted} ALTER COLUMN {_quote(connection, column.name)} {action}"
                    ),
                )
            elif column.nullable or not _has_nulls(cr, table, column.name):
                needs_rebuild = True

    # foreign keys (compare referred table and ON DELETE per column)
    declared_fks = {
        fk.parent.name: fk
        for constraint in table.foreign_key_constraints
        for fk in constraint.elements
    }
    reflected_fks = _foreign_keys(cr, inspector, table.name)
    for column_name, fk in declared_fks.items():
        if column_name not in reflected:
            continue  # added with the column
        current = reflected_fks.get(column_name)
        wanted_ondelete = (fk.ondelete or "NO ACTION").upper()
        if current is not None:
            current_ondelete = (current.get("options", {}).get("ondelete") or "NO ACTION").upper()
            if (
                current["referred_table"] == fk.column.table.name
                and current_ondelete == wanted_ondelete
            ):
                continue
        if dialect == "postgresql":
            if current is not None and current.get("name"):
                cr.execute(
                    sa.text(
                        f"ALTER TABLE {quoted} DROP CONSTRAINT {_quote(connection, current['name'])}"
                    )
                )
            _try(cr, AddConstraint(fk.constraint))  # type: ignore[arg-type]
        else:
            needs_rebuild = True

    # check constraints
    declared_checks = {
        constraint.name: constraint
        for constraint in table.constraints
        if isinstance(constraint, sa.CheckConstraint) and constraint.name
    }
    reflected_checks = {
        check["name"]: check
        for check in inspector.get_check_constraints(table.name)
        if check.get("name")
    }
    for name, constraint in declared_checks.items():
        if name not in reflected_checks:
            if dialect == "postgresql":
                _try(cr, AddConstraint(constraint))
            else:
                needs_rebuild = True
    for name in reflected_checks:
        if name not in declared_checks and str(name).startswith(f"{table.name}_"):
            if dialect == "postgresql":
                cr.execute(DropConstraint(sa.CheckConstraint("true", name=name, table=table)))  # type: ignore[arg-type]
            else:
                needs_rebuild = True

    # indexes
    if not needs_rebuild:
        _sync_indexes(cr, inspector, table)
    return needs_rebuild


def _foreign_keys(cr: Cursor, inspector: Any, table_name: str) -> dict[str, dict[str, Any]]:
    """``{column: foreign key}`` of a table of the database, as the inspector describes them."""
    if cr.dialect != "sqlite":
        return {
            fk["constrained_columns"][0]: fk
            for fk in inspector.get_foreign_keys(table_name)
            if len(fk["constrained_columns"]) == 1
        }
    # the inspector misses the ON DELETE of columns that ALTER TABLE added
    info = sa.func.pragma_foreign_key_list(table_name).table_valued("from", "table", "on_delete")
    return {
        row["from"]: {"referred_table": row["table"], "options": {"ondelete": row["on_delete"]}}
        for row in cr.execute(sa.select(info)).mappings()
    }


def _sync_indexes(cr: Cursor, inspector: Any, table: sa.Table) -> None:
    existing = _index_names(cr, inspector, table.name)
    declared = {index.name: index for index in table.indexes}
    for name, index in declared.items():
        if name not in existing:
            _try(cr, CreateIndex(index))
    for name in existing:
        if (
            name not in declared
            and str(name).startswith(f"{table.name}__")
            and str(name).endswith("_index")
        ):
            cr.execute(DropIndex(sa.Index(name, table.c.id)))


def _index_names(cr: Cursor, inspector: Any, table_name: str) -> set[str]:
    """The names of a table's indexes, those on expressions included (SQLAlchemy does not
    reflect them on SQLite)."""
    if cr.dialect == "sqlite":
        return {name for name, _sql in _sqlite_indexes(cr, table_name)}
    return {index["name"] for index in inspector.get_indexes(table_name) if index.get("name")}


def _sqlite_indexes(cr: Cursor, table_name: str) -> list[tuple[str, str]]:
    """``(name, CREATE INDEX statement)`` of the indexes made on a table."""
    master = sa.table("sqlite_master", sa.column("name"), sa.column("sql"), sa.column("type"),
                      sa.column("tbl_name"))  # fmt: skip
    stmt = sa.select(master.c.name, master.c.sql).where(
        master.c.type == "index", master.c.tbl_name == table_name, master.c.sql.is_not(None)
    )
    return [(row.name, row.sql) for row in cr.execute(stmt).all()]


def _indexes_on(cr: Cursor, inspector: Any, table_name: str, columns: Iterable[str]) -> list[str]:
    """The names of a table's indexes that use one of ``columns``, in an expression or not."""
    wanted = set(columns)
    if cr.dialect == "sqlite":
        return [
            name for name, sql in _sqlite_indexes(cr, table_name)
            if any(re.search(rf"\b{re.escape(c)}\b", sql.partition("(")[2]) for c in wanted)
        ]  # fmt: skip
    found = []
    for index in inspector.get_indexes(table_name):
        text = " ".join(str(x) for x in index.get("expressions") or ())
        used = {c for c in wanted if re.search(rf"\b{re.escape(c)}\b", text)}
        if index.get("name") and (used or wanted & set(index["column_names"])):
            found.append(index["name"])
    return found


def _has_nulls(cr: Cursor, table: sa.Table, column: str) -> bool:
    stmt = sa.select(sa.literal(1)).select_from(table).where(table.c[column].is_(None)).limit(1)
    return cr.execute(stmt).first() is not None


def _try(cr: Cursor, statement: Any) -> bool:
    """Run DDL in a savepoint; log and continue when existing data prevents it."""
    try:
        with cr.savepoint(flush=False):
            cr.execute(statement)
    except db_errors.DatabaseError as exc:
        _logger.warning("schema change skipped (%s): %s", exc, statement)
        return False
    return True


def _add_column(
    cr: Cursor, table: sa.Table, column: sa.Column[Any], dialect: str, default: Any = None
) -> None:
    connection = cr.connection
    spec = str(CreateColumn(column).compile(dialect=connection.dialect))
    spec = spec.replace(" NOT NULL", "")  # added nullable; existing rows have no value
    quoted = _quote(connection, table.name)
    fks = list(column.foreign_keys)
    if dialect == "sqlite" and fks:
        fk = fks[0]
        spec += (
            f" REFERENCES {_quote(connection, fk.column.table.name)}(id)"
            f" ON DELETE {(fk.ondelete or 'NO ACTION').upper()}"
        )
    cr.execute(sa.text(f"ALTER TABLE {quoted} ADD COLUMN {spec}"))
    if default is not None:  # existing rows get the field's default
        lift_guards(cr)
        cr.execute(
            sa.update(table).where(table.c[column.name].is_(None)).values({column.name: default})
        )
    if dialect == "postgresql":
        for fk in fks:
            cr.execute(AddConstraint(fk.constraint))  # type: ignore[arg-type]
        if not column.nullable:
            _try(
                cr,
                sa.text(
                    f"ALTER TABLE {quoted} ALTER COLUMN {_quote(connection, column.name)} SET NOT NULL"
                ),
            )


def _create_table_sql(
    connection: sa.Connection, table: sa.Table, name: str, dropped: set[str], relaxed: set[str]
) -> str:
    """``CREATE TABLE name (…)`` for ``table`` without the ``dropped`` columns; ``relaxed``
    columns are created without ``NOT NULL``."""
    compiler: Any = connection.dialect.ddl_compiler(connection.dialect, None)  # type: ignore[arg-type]
    lines = [
        compiler.get_column_specification(c).replace(" NOT NULL", "") if c.name in relaxed
        else compiler.get_column_specification(c)
        for c in table.columns
        if c.name not in dropped
    ]  # fmt: skip
    primary = [c.name for c in table.primary_key.columns if c.name not in dropped]
    if primary:
        lines.append("PRIMARY KEY (" + ", ".join(_quote(connection, c) for c in primary) + ")")
    for constraint in table.constraints:
        if isinstance(constraint, sa.ForeignKeyConstraint):
            if any(column.name in dropped for column in constraint.columns):
                continue
        elif isinstance(constraint, sa.CheckConstraint):
            if any(column in str(constraint.sqltext) for column in dropped):
                continue
        elif not isinstance(constraint, sa.UniqueConstraint):
            continue
        lines.append(compiler.process(constraint))
    return f"CREATE TABLE {_quote(connection, name)} (" + ", ".join(lines) + ")"


def _sqlite_rebuild(cr: Cursor, table: sa.Table, inspector: Any, drop: Iterable[str] = ()) -> None:
    """Recreate ``table`` from its declaration, keeping the data of the common columns."""
    lift_guards(cr)  # those of other tables may name this one, which is away for a moment
    connection = cr.connection
    dropped = set(drop)
    current = {column["name"] for column in inspector.get_columns(table.name)}
    keep = [c.name for c in table.columns if c.name not in dropped and c.name in current]
    tmp = f"_rebuild_{table.name}"
    relaxed = {
        c.name for c in table.columns
        if not c.nullable and not c.primary_key and c.name in current and _has_nulls(cr, table, c.name)
    }  # fmt: skip
    if relaxed:
        _logger.warning(
            "%s: keeping %s nullable, existing rows have no value", table.name, sorted(relaxed)
        )
    create_sql = _create_table_sql(connection, table, tmp, dropped, relaxed)
    quoted = _quote(connection, table.name)
    column_list = ", ".join(_quote(connection, name) for name in keep)

    def rebuild(dbapi: Any) -> None:
        cursor = dbapi.cursor()
        cursor.execute("PRAGMA foreign_keys = OFF")
        try:
            cursor.execute("BEGIN")
            cursor.execute(create_sql)
            # identifiers only, quoted by the dialect: no values are interpolated
            cursor.execute(
                f"INSERT INTO {_quote(connection, tmp)} ({column_list}) SELECT {column_list} FROM {quoted}"  # noqa: S608
            )
            cursor.execute(f"DROP TABLE {quoted}")
            cursor.execute(f"ALTER TABLE {_quote(connection, tmp)} RENAME TO {quoted}")
            problems = cursor.execute(f"PRAGMA foreign_key_check({quoted})").fetchall()
            if problems:
                raise db_errors.ForeignKeyViolation(
                    f"rebuilding {table.name}: {len(problems)} broken references"
                )
            cursor.execute("COMMIT")
        except BaseException:
            cursor.execute("ROLLBACK")
            raise
        finally:
            cursor.execute("PRAGMA foreign_keys = ON")
            cursor.close()

    cr.run_without_transaction(rebuild)
    for index in table.indexes:
        if not {c.name for c in index.columns} & dropped:
            _try(cr, CreateIndex(index))


def drop_tables(cr: Cursor, table_names: Iterable[str]) -> list[str]:
    """Drop tables (and what references them through foreign keys, on PostgreSQL).

    On SQLite, a table is dropped only once no other table of the set references it: SQLite
    checks the foreign keys of the remaining tables when it empties a dropped one.
    """
    connection = cr.connection
    inspector = sa.inspect(connection)
    existing = set(inspector.get_table_names())
    names = [name for name in dict.fromkeys(table_names) if name in existing]
    if connection.dialect.name == "sqlite":
        references = {
            name: {fk["referred_table"] for fk in inspector.get_foreign_keys(name)} - {name}
            for name in names
        }
        ordered: list[str] = []
        while names:
            free = [n for n in names if not any(n in references[o] for o in names if o != n)]
            pick = free[0] if free else names[0]  # a cycle: drop in the given order
            ordered.append(pick)
            names.remove(pick)
        names = ordered
    statements = []
    for name in names:
        drop_search(cr, name)
        suffix = " CASCADE" if connection.dialect.name == "postgresql" else ""
        statement = f"DROP TABLE {_quote(connection, name)}{suffix}"
        cr.execute(sa.text(statement))
        statements.append(statement)
    return statements


def drop_columns(cr: Cursor, table_name: str, columns: Iterable[str]) -> list[str]:
    """Drop columns of ``table_name`` (SQLite rebuilds the table when they are referenced)."""
    connection = cr.connection
    inspector = sa.inspect(connection)
    present = {column["name"] for column in inspector.get_columns(table_name)}
    columns = [c for c in columns if c in present]
    statements: list[str] = []
    if not columns:
        return statements
    quoted = _quote(connection, table_name)
    for index_name in _indexes_on(cr, inspector, table_name, columns):
        statement = f"DROP INDEX {_quote(connection, index_name)}"
        cr.execute(sa.text(statement))
        statements.append(statement)
    if connection.dialect.name == "postgresql":
        for column in columns:
            statement = f"ALTER TABLE {quoted} DROP COLUMN {_quote(connection, column)} CASCADE"
            cr.execute(sa.text(statement))
            statements.append(statement)
        return statements
    # triggers may name the columns; the next `sync_search` and `sync_guards` make them again
    drop_search(cr, table_name)
    lift_guards(cr)
    referenced = {fk["constrained_columns"][0] for fk in inspector.get_foreign_keys(table_name)}
    # SQLite cannot drop a column a CHECK constraint uses either
    for check in inspector.get_check_constraints(table_name):
        text = str(check.get("sqltext") or "")
        referenced.update(c for c in columns if re.search(rf"\b{re.escape(c)}\b", text))
    if not set(columns) & referenced:
        for column in columns:
            statement = f"ALTER TABLE {quoted} DROP COLUMN {_quote(connection, column)}"
            cr.execute(sa.text(statement))
            statements.append(statement)
        return statements
    table = sa.Table(table_name, sa.MetaData(), autoload_with=connection)
    _sqlite_rebuild(cr, table, inspector, drop=columns)
    statements.append(f"-- rebuilt {table_name} without {', '.join(columns)}")
    return statements


def _company_column(cr: Cursor, table: sa.Table, column: sa.Column[Any], dialect: str) -> None:
    """Turn the values of a column into ``{"<main company id>": value}`` objects (PostgreSQL
    also changes the column type to ``jsonb``)."""
    connection = cr.connection
    companies = sa.table("org_company", sa.column("id", sa.Integer()))
    found = (
        cr.execute(sa.select(sa.func.min(companies.c.id))).scalar()
        if sa.inspect(connection).has_table("org_company")
        else None
    )
    key = str(int(found or 0))  # an integer: safe to inline in the DDL below
    quoted, name = _quote(connection, table.name), _quote(connection, column.name)
    if dialect == "postgresql":
        statement = (
            f"ALTER TABLE {quoted} ALTER COLUMN {name} TYPE jsonb USING "
            f"CASE WHEN {name} IS NULL THEN NULL ELSE jsonb_build_object('{key}', {name}) END"
        )
        lift_guards(cr)
        _try(cr, sa.text(statement))
        return
    values = sa.table(table.name, sa.column(column.name))
    value = values.c[column.name]
    _convert(cr, value, sa.cast(value, sa.Text()), key)


def _translate_column(cr: Cursor, table: sa.Table, column: sa.Column[Any], dialect: str) -> None:
    """Turn the texts of a column into ``{"en_US": text}`` objects (PostgreSQL also changes
    the column type to ``jsonb``; SQLite keeps it and only converts the values)."""
    connection = cr.connection
    quoted, name = _quote(connection, table.name), _quote(connection, column.name)
    if dialect == "postgresql":
        statement = (
            f"ALTER TABLE {quoted} ALTER COLUMN {name} TYPE jsonb USING "
            f"CASE WHEN {name} IS NULL THEN NULL ELSE jsonb_build_object('en_US', {name}) END"
        )
        lift_guards(cr)
        _try(cr, sa.text(statement))
        return
    texts = sa.table(table.name, sa.column(column.name, sa.Text()))
    value = texts.c[column.name]
    _convert(cr, value, value, "en_US")


def _convert(cr: Cursor, column: Any, text: Any, key: str) -> None:
    """Turn the values of ``column`` (``text``: as texts) that are not objects yet into
    ``{key: value}`` (SQLite). Every sync looks for some, and mostly nothing is written."""
    left = sa.and_(
        column.is_not(None),
        sa.or_(sa.func.json_valid(text) == 0, sa.func.json_type(text) != "object"),
    )
    if cr.execute(sa.select(sa.literal(1)).where(left).limit(1)).first() is None:
        return
    lift_guards(cr)
    values = {column.name: sa.func.json_object(key, column)}
    _try(cr, sa.update(column.table).where(left).values(values))
