# SPDX-License-Identifier: Apache-2.0
"""Migration scripts run when a module is upgraded.

An addon keeps them in ``migrations/<version>/``, one folder per version that needs them::

    migrations/0.2.0/pre_rename_column.py    # before the schema sync (use SQL: env.cr)
    migrations/0.2.0/post_fill_values.py     # after the schema sync and the data files
    migrations/0.2.0/end_cleanup.py          # after every upgraded module ran its post scripts

Each script defines ``migrate(env, version)``, where ``version`` is the version installed
before the upgrade. Upgrading from ``A`` to ``B`` runs the folders with ``A < version <= B``,
oldest first, and the scripts of a folder in file-name order.

An upgrade drops the columns of fields and the tables of models that are gone. When they only
changed their name, a ``pre_`` script says so and their data stays::

    from modora.modules.migrations import rename_field, rename_model

    def migrate(env, version):
        rename_field(env, "library.book", "name", "title")
        rename_model(env, "library.lending", "library.loan")
"""

from __future__ import annotations

import logging
import runpy
from pathlib import Path
from typing import Any, Literal

import sqlalchemy as sa

from modora.modules.manifest import parse_version
from modora.orm.search_index import drop_search

__all__ = ["STAGES", "Stage", "migration_scripts", "rename_field", "rename_model", "run_scripts"]

Stage = Literal["pre", "post", "end"]
STAGES: tuple[Stage, ...] = ("pre", "post", "end")
_logger = logging.getLogger(__name__)


def _key(version: str) -> tuple[int, ...]:
    parts = parse_version(version)
    return parts + (0,) * (4 - len(parts))


def migration_scripts(
    addon_path: Path, installed: str, target: str, stage: Stage
) -> list[tuple[str, Path]]:
    """``(version, script)`` pairs of ``stage`` to run when upgrading ``installed`` → ``target``."""
    root = addon_path / "migrations"
    if not root.is_dir():
        return []
    low, high = _key(installed), _key(target)
    folders: list[tuple[tuple[int, ...], str, Path]] = []
    for folder in root.iterdir():
        if not folder.is_dir():
            continue
        try:
            key = _key(folder.name)
        except ValueError:
            _logger.warning("ignoring migrations folder %s: not a version", folder)
            continue
        if low < key <= high:
            folders.append((key, folder.name, folder))
    scripts: list[tuple[str, Path]] = []
    for _order, version, folder in sorted(folders):
        scripts.extend((version, script) for script in sorted(folder.glob(f"{stage}_*.py")))
    return scripts


def run_scripts(env: Any, module: str, scripts: list[tuple[str, Path]], installed: str) -> None:
    """Run migration ``scripts`` of ``module``; each gets ``migrate(env, installed)``."""
    for version, script in scripts:
        namespace = runpy.run_path(str(script), run_name=f"modora.addons.{module}.migrations")
        migrate = namespace.get("migrate")
        if not callable(migrate):
            raise RuntimeError(f"{script}: a migration script must define migrate(env, version)")
        _logger.info("module %s: running migration %s/%s", module, version, script.name)
        migrate(env, installed)


# ---------------------------------------------------------------- renaming


def rename_field(env: Any, model: str, old: str, new: str) -> None:
    """Keep the data of field ``old`` of ``model`` that the new code calls ``new`` (for ``pre_``
    scripts): its column, its attachments, its default values and its logged changes.

    Domains and expressions that people saved with the old name (favourites, automation
    rules, customized views) are not rewritten."""
    cls = env.registry[model]
    field = cls._fields.get(new)
    if field is None:
        raise ValueError(f"rename_field: {model} has no field {new!r}")
    columns = _columns(env, cls._table)
    if field.column and old in columns and new not in columns:
        drop_search(env.cr, cls._table)  # the schema sync makes it again
        quote = env.cr.connection.dialect.identifier_preparer.quote
        env.cr.execute(
            sa.text(f"ALTER TABLE {quote(cls._table)} RENAME COLUMN {quote(old)} TO {quote(new)}")
        )
    _replace(env, "sys_model_field", "name", old, new, model=model)
    _replace(env, "sys_attachment", "res_field", old, new, res_model=model)
    _replace(env, "sys_field_default", "field_name", old, new, model=model)
    _replace(env, "mail_message_change", "field_name", old, new, res_model=model)


def rename_model(env: Any, old: str, new: str) -> None:
    """Keep the records of model ``old`` that the new code calls ``new`` (for ``pre_`` scripts):
    its table, the relation tables of its many2many fields, and every row naming the model
    (external ids, attachments, messages, activities, access rules, views …)."""
    if new not in env.registry:
        raise ValueError(f"rename_model: there is no model {new!r}")
    cr = env.cr
    quote = cr.connection.dialect.identifier_preparer.quote
    models = sa.table("sys_model", sa.column("name"), sa.column("table"))
    old_table = cr.execute(sa.select(models.c.table).where(models.c.name == old)).scalar()
    table = env.registry[new]._table
    if old_table and old_table != table and _columns(env, old_table):
        if _columns(env, table):
            raise ValueError(f"rename_model: the table {table!r} exists already")
        drop_search(cr, old_table)
        _drop_named_after(cr, old_table)
        cr.execute(sa.text(f"ALTER TABLE {quote(old_table)} RENAME TO {quote(table)}"))
        _replace(env, "sys_model", "table", old_table, table, name=old)
    _rename_relations(env, old, new)
    _replace(env, "sys_model", "name", old, new)
    _replace(env, "sys_model_field", "model", old, new)
    _replace(env, "sys_model_field", "relation", old, new)
    for cls in env.registry.models.values():
        if cls._abstract or cls._virtual:
            continue
        for name in ("model", "res_model"):
            field = cls._fields.get(name)
            if field is not None and field.column and cls._table != "sys_model_field":
                _replace(env, cls._table, name, old, new)


def _rename_relations(env: Any, old: str, new: str) -> None:
    """Rename the relation tables whose names or columns follow from the model's table."""
    cr = env.cr
    quote = cr.connection.dialect.identifier_preparer.quote
    names = ["model", "name", "relation_table", "column1", "column2"]
    rows = sa.table("sys_model_field", *map(sa.column, names))
    known = {
        (row.model, row.name): row
        for row in cr.execute(sa.select(rows).where(rows.c.relation_table.is_not(None)))
    }
    for cls in env.registry.models.values():
        for field in cls._fields.values():
            if field.type != "many2many" or new not in (cls._name, field.comodel_name):
                continue
            row = known.get((old if cls._name == new else cls._name, field.name))
            if row is None:
                continue
            before = (row.relation_table, row.column1, row.column2)
            relation, *after = field.relation, field.column1, field.column2
            if before == (relation, *after):
                continue
            if before[0] != relation and _columns(env, before[0]) and not _columns(env, relation):
                _drop_named_after(cr, before[0])
                cr.execute(sa.text(f"ALTER TABLE {quote(before[0])} RENAME TO {quote(relation)}"))
            columns = _columns(env, relation)
            for column, name in zip(before[1:], after, strict=True):
                if column != name and column in columns and name not in columns:
                    cr.execute(
                        sa.text(
                            f"ALTER TABLE {quote(relation)} RENAME COLUMN "
                            f"{quote(column)} TO {quote(name)}"
                        )
                    )
            where = {"model": row.model, "name": row.name}
            for column, value in zip(names[2:], (relation, *after), strict=True):
                _replace(env, "sys_model_field", column, getattr(row, column), value, **where)


def _drop_named_after(cr: Any, table: str) -> None:
    """Drop the indexes and checks named after a table about to be renamed: the schema sync
    makes them again under the new name."""
    connection = cr.connection
    quote = connection.dialect.identifier_preparer.quote
    inspector = sa.inspect(connection)
    unique = {item["name"] for item in inspector.get_unique_constraints(table)}
    if cr.dialect == "sqlite":
        master = sa.table("sqlite_master", *map(sa.column, ("name", "type", "tbl_name", "sql")))
        stmt = sa.select(master.c.name).where(
            master.c.type == "index", master.c.tbl_name == table, master.c.sql.is_not(None)
        )
        indexes = list(cr.execute(stmt).scalars())
    else:
        indexes = [item["name"] for item in inspector.get_indexes(table)]
        for check in inspector.get_check_constraints(table):
            if str(check["name"]).startswith(f"{table}_"):
                cr.execute(sa.text(
                    f"ALTER TABLE {quote(table)} DROP CONSTRAINT {quote(check['name'])}"
                ))  # fmt: skip
    for name in indexes:
        if name and name.startswith(f"{table}_") and name not in unique:
            cr.execute(sa.text(f"DROP INDEX {quote(name)}"))


def _columns(env: Any, table: str) -> set[str]:
    """The columns of a table of the database (none: there is no such table)."""
    inspector = sa.inspect(env.cr.connection)
    if not inspector.has_table(table):
        return set()
    return {column["name"] for column in inspector.get_columns(table)}


def _replace(env: Any, table: str, column: str, old: Any, new: Any, **where: Any) -> None:
    """``UPDATE table SET column = new WHERE column = old`` (and ``where``), when the database
    has the table and its columns."""
    if old == new or not {column, *where} <= _columns(env, table):
        return
    target = sa.table(table, sa.column(column), *map(sa.column, where))
    stmt = sa.update(target).where(target.c[column] == old).values({column: new})
    for name, value in where.items():
        stmt = stmt.where(target.c[name] == value)
    env.cr.execute(stmt)
