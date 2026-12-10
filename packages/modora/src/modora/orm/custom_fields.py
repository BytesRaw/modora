# SPDX-License-Identifier: Apache-2.0
"""Custom fields: typed fields added at runtime, without DDL or a registry rebuild (P11.10).

A model opts in with ``_custom_fields = True`` and gets a ``custom`` JSON column (``jsonb`` on
PostgreSQL). Each ``sys.custom_field`` row becomes a field of the model named ``custom_<…>``
whose value is the key of that name in the column:

* reading computes the values of all custom fields of a record from its ``custom`` value
  (prefetched with the row), and writing merges them back into it, one ``UPDATE`` per group
  of records ending with the same JSON value;
* domains, ``order`` and ``read_group`` use the SQL value of the key (:func:`sql_value`):
  ``custom ->> 'custom_size'`` (cast to a number, a boolean or an integer id by type), so
  custom fields filter, sort and group in the database like columns; on PostgreSQL an
  indexed custom field gets an expression index on that very expression;
* the registry keeps the fields of every model in step with the table through a stamp
  (``sys_registry_signal`` row 5) bumped when a definition changes: :func:`sync` compares
  it with the stamp the registry was last synced at and installs the new definitions in
  place (:func:`install`), so other processes pick them up on their next request.
"""

from __future__ import annotations

import json as stdlib_json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa

from modora.orm import fields as f

if TYPE_CHECKING:
    from modora.db import Cursor
    from modora.orm.models import BaseModel
    from modora.orm.registry import Registry

COLUMN = "custom"
"""The JSON column holding the custom values of a record."""

PREFIX = "custom_"
"""Custom field names start with this prefix."""

CUSTOM_TYPES = {
    "char": "char",
    "number": "float",
    "date": "date",
    "boolean": "boolean",
    "selection": "selection",
    "many2one": "many2one",
}
"""``sys.custom_field`` kinds → field types."""

_STAMP_ID = 5  # row of sys_registry_signal counting changes of custom field definitions
_SIGNAL = sa.table(
    "sys_registry_signal", sa.column("id", sa.Integer), sa.column("sequence", sa.Integer)
)
_NAME = re.compile(rf"^{PREFIX}[a-z][a-z0-9_]*$")


@dataclass(frozen=True)
class Definition:
    """One custom field, as ``sys.custom_field`` stores it."""

    model: str
    name: str
    kind: str
    string: str
    help: str | None = None
    selection: tuple[tuple[str, str], ...] = ()
    relation: str | None = None
    index: bool = False
    sequence: int = 10


def valid_name(name: str) -> bool:
    """Whether ``name`` is a valid custom field name (``custom_`` + lowercase identifier)."""
    return bool(_NAME.match(name)) and len(name) <= 63


# ---------------------------------------------------------------- values
def to_json(field: f.Field[Any], value: Any) -> Any:
    """A cache value of custom field ``field`` → its JSON value (``None``: no value)."""
    if value is None or (value is False and field.type != "boolean"):
        return None
    if field.type == "many2one":
        return value if isinstance(value, int) else getattr(value, "id", None) or None
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    if field.type == "float":
        return float(value)
    if field.type == "boolean":
        return bool(value)
    return value


def from_json(field: f.Field[Any], value: Any) -> Any:
    """A JSON value of custom field ``field`` → its cache value."""
    if value is None:
        return False if field.type == "boolean" else None
    try:
        if field.type == "date":
            return date.fromisoformat(str(value)[:10])
        if field.type == "float":
            return float(value)
        if field.type == "boolean":
            return bool(value)
        if field.type == "many2one":
            return int(value) or None
    except (TypeError, ValueError):
        return None
    return value


def sql_value(field: f.Field[Any], column: Any) -> Any:
    """The SQL value of custom field ``field`` in ``column`` (the ``custom`` column of a table
    or alias): the key's text, number, boolean or integer."""
    item = column[field.name]
    if field.type == "float":
        return item.as_float()
    if field.type == "many2one":
        return item.as_integer()
    if field.type == "boolean":
        return item.as_boolean()
    return item.as_string()


def compute(records: BaseModel) -> None:
    """Assign the values of every custom field of ``records`` from their ``custom`` column."""
    custom_fields = [x for x in records._fields.values() if x.custom]
    if not custom_fields:
        return
    rows = [(record, record[COLUMN] or {}) for record in records]
    for field in custom_fields:
        values = [(record, from_json(field, data.get(field.name))) for record, data in rows]
        if field.type == "many2one":  # values pointing to deleted records read as empty
            ids = {v for _r, v in values if v}
            comodel = records.env[field.comodel_name].sudo()
            alive = set(comodel.browse(sorted(ids)).exists().ids) if ids else set()
            values = [(r, v if v in alive else None) for r, v in values]
        for record, value in values:
            record[field.name] = value


def inverse(records: BaseModel) -> None:
    """Merge the custom field values cached for ``records`` into their ``custom`` column."""
    cache = records.env.transaction.cache
    custom_fields = [x for x in records._fields.values() if x.custom]
    groups: dict[str, tuple[dict[str, Any], list[int]]] = {}
    for record in records:
        id_ = record._ids[0]
        data = dict(record[COLUMN] or {})
        for field in custom_fields:
            field_cache = cache.get(field)
            if field_cache is None or id_ not in field_cache:
                continue
            value = to_json(field, field_cache[id_])
            if value is None:
                data.pop(field.name, None)
            else:
                data[field.name] = value
        key = stdlib_json.dumps(data, sort_keys=True, default=str)
        groups.setdefault(key, (data, []))[1].append(id_)
    for data, ids in groups.values():
        records.browse(ids).write({COLUMN: data or None})


# ---------------------------------------------------------------- registry
def make_field(definition: Definition) -> f.Field[Any]:
    """A field template for ``definition``."""
    args: dict[str, Any] = {"string": definition.string, "custom": True}
    if definition.help:
        args["help"] = definition.help
    kind = definition.kind
    if kind == "char":
        return f.Char(**args)
    if kind == "number":
        return f.Float(**args)
    if kind == "date":
        return f.Date(**args)
    if kind == "boolean":
        return f.Boolean(**args)
    if kind == "selection":
        return f.Selection(list(definition.selection), **args)
    if kind == "many2one":
        if not definition.relation:
            raise ValueError(f"{definition.model}.{definition.name}: a many2one needs a model")
        return f.Many2one(definition.relation, ondelete="set null", **args)
    raise ValueError(f"unknown custom field kind {kind!r}")


def install(registry: Registry, definitions: Iterable[Definition]) -> None:
    """Make the custom fields of the registry's models exactly ``definitions``. Unchanged
    fields are kept; the field mappings of the models and the registry's dependency maps are
    replaced as a whole, so threads reading them see either the old or the new set."""
    wanted: dict[str, list[Definition]] = {}
    for definition in definitions:
        cls = registry.models.get(definition.model)
        if cls is None or not getattr(cls, "_custom_fields", False):
            continue  # the model went away with its module
        if definition.kind == "many2one" and definition.relation not in registry.models:
            continue
        wanted.setdefault(definition.model, []).append(definition)
    with registry.lock:
        current: dict[str, dict[str, Definition]] = registry.custom_definitions
        triggers = dict(registry.field_triggers)
        computed = dict(registry.field_computed)
        changed = False
        for model_name, cls in registry.models.items():
            if not getattr(cls, "_custom_fields", False) or cls._abstract:
                continue
            ordered = sorted(wanted.get(model_name, ()), key=lambda d: d.sequence)  # stable
            new_defs = {d.name: d for d in ordered}
            old_defs = current.get(model_name, {})
            if list(new_defs.items()) == list(old_defs.items()):
                continue
            changed = True
            kept = {n: x for n, x in cls._fields.items() if not x.custom}
            added: list[f.Field[Any]] = []
            for name, definition in new_defs.items():
                existing = cls._fields.get(name)
                if existing is not None and existing.custom and old_defs.get(name) == definition:
                    field = existing
                else:
                    field = f.Field.merge([make_field(definition)])
                    field.setup_base(cls, name)
                    field.setup_full(cls, registry)
                    field.module = None
                    setattr(cls, name, field)
                kept[name] = field
                added.append(field)
            for name in old_defs:
                if name not in new_defs and isinstance(cls.__dict__.get(name), f.Field):
                    delattr(cls, name)
            for old in (x for x in cls._fields.values() if x.custom):
                computed.pop(old, None)
            for field in added:
                computed[field] = list(added)
            column = kept[COLUMN]
            triggers[column] = [
                entry for entry in triggers.get(column, []) if not entry[0].custom
            ] + [(field, ()) for field in added]
            cls._fields = kept
            current = {**current, model_name: new_defs}
        if changed:
            registry.field_triggers = triggers
            registry.field_computed = computed
            registry.custom_definitions = current
            for key in ("views", "http.openapi"):
                registry.cache.pop(key, None)


def read_stamp(cr: Cursor) -> int:
    """The custom field stamp: from the signals read at the start of the request, else from
    the table (one query; registries built by the module loader have it)."""
    signals = getattr(cr, "signals", None)
    if signals is not None:
        return signals.get(_STAMP_ID, 0)
    stmt = sa.select(_SIGNAL.c.sequence).where(_SIGNAL.c.id == _STAMP_ID)
    return int(cr.execute(stmt).scalar() or 0)


def load(registry: Registry, cr: Cursor) -> list[Definition]:
    """The definitions stored in ``sys_custom_field`` (read in ``cr``'s transaction)."""
    if "sys.custom_field" not in registry:
        return []
    table = registry["sys.custom_field"]._sa_table
    rows = cr.execute(
        sa.select(
            table.c.model, table.c.name, table.c.field_type, table.c.string, table.c.help,
            table.c.selection, table.c.relation, table.c.indexed, table.c.sequence,
        ).order_by(table.c.sequence, table.c.id)
    ).all()  # fmt: skip
    return [
        Definition(
            model=row.model, name=row.name, kind=row.field_type, string=row.string,
            help=row.help or None, selection=parse_selection(row.selection or ""),
            relation=row.relation or None, index=bool(row.indexed), sequence=row.sequence or 10,
        )
        for row in rows
    ]  # fmt: skip


def sync(registry: Registry, cr: Cursor, stamp: int | None = None) -> None:
    """Install the stored definitions when the stamp (read if not given) moved since the
    registry last synced."""
    if "sys.custom_field" not in registry:
        return
    if stamp is None:
        stamp = read_stamp(cr)
    if stamp == registry.custom_stamp:
        return
    install(registry, load(registry, cr))
    registry.custom_stamp = stamp


def reload(registry: Registry, cr: Cursor) -> None:
    """Install the definitions this transaction sees now (it changed them); the next
    :func:`sync` reads them again, after the commit or the rollback."""
    install(registry, load(registry, cr))
    registry.custom_stamp = None


def bump_stamp(cr: Cursor) -> None:
    """Count a change of definitions (at commit), so every process syncs its registry."""
    stmt = (
        sa.update(_SIGNAL).where(_SIGNAL.c.id == _STAMP_ID).values(sequence=_SIGNAL.c.sequence + 1)
    )
    if cr.execute(stmt).rowcount == 0:  # type: ignore[attr-defined]
        cr.execute(sa.insert(_SIGNAL).values(id=_STAMP_ID, sequence=1))


def parse_selection(text: str) -> tuple[tuple[str, str], ...]:
    """Selection options from text, one per line: ``value: Label`` or just ``Label`` (the
    value is then the label in lowercase with underscores)."""
    options: list[tuple[str, str]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        value, sep, label = line.partition(":")
        if not sep:
            label = value
            value = re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")
        value, label = value.strip(), label.strip()
        if value and value not in dict(options):
            options.append((value, label or value))
    return tuple(options)


def _index_name(model: BaseModel, name: str) -> str:
    return f"{model._table}__{name}_cindex"[:63]


def create_index_statement(model: BaseModel, field: f.Field[Any]) -> str | None:
    """The DDL creating the expression index of custom field ``field`` on PostgreSQL (the
    expression queries use, so the planner matches it); ``None`` on other databases."""
    if model.env.cr.dialect != "postgresql":
        return None
    from sqlalchemy.dialects import postgresql

    expression = sql_value(field, model._sa_table.c[COLUMN])
    text = str(
        expression.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    )
    name = _index_name(model, field.name)
    return f'CREATE INDEX IF NOT EXISTS "{name}" ON "{model._table}" (({text}))'


def drop_index_statement(model: BaseModel, name: str) -> str | None:
    """The DDL dropping the expression index of custom field ``name`` (PostgreSQL)."""
    if model.env.cr.dialect != "postgresql":
        return None
    return f'DROP INDEX IF EXISTS "{_index_name(model, name)}"'


def strip_values(model: BaseModel, names: Mapping[str, Any] | Iterable[str]) -> None:
    """Remove the keys ``names`` from the ``custom`` column of every row of ``model``."""
    keys = [name for name in names if valid_name(name)]
    if not keys:
        return
    cr = model.env.cr
    table = model._sa_table
    column = table.c[COLUMN]
    if cr.dialect == "postgresql":
        value: Any = column
        for key in keys:
            value = value.op("-")(sa.literal(key, sa.Text))
        is_object = sa.func.jsonb_typeof(column) == "object"
    else:
        paths = [sa.literal(f'$."{key}"') for key in keys]
        value = sa.func.json_remove(column, *paths)
        is_object = sa.func.json_type(column) == "object"
    # rows without values may hold SQL NULL or a JSON null
    cr.execute(sa.update(table).where(column.is_not(None), is_object).values({COLUMN: value}))
