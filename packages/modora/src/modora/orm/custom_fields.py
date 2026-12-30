# SPDX-License-Identifier: Apache-2.0
"""Custom fields: fields made in the client, without DDL or a registry rebuild (P11.10, P26;
ARCHITECTURE §4.6, §6.7).

A model opts in with ``_custom_fields = True`` and gets a ``custom`` JSON column (``jsonb`` on
PostgreSQL). Each ``sys.custom_field`` row becomes a field of the model named ``custom_<…>``.
Most are *keyed* (``Field.keyed``): their value is the key of that name in the column:

* reading computes the values of all keyed fields of a record from its ``custom`` value
  (:func:`compute`; it is prefetched with the row), writing merges them back into it
  (:func:`store`), and creating records puts them in the ``INSERT`` (:func:`pack`);
* domains, ``order`` and ``read_group`` use the SQL value of the key (:func:`sql_value`):
  ``custom ->> 'custom_size'`` (cast to a number, a boolean or an integer id by type), so
  custom fields filter, sort and group in the database like columns; on PostgreSQL an
  indexed custom field gets an expression index on that very expression;
* a field with a formula (:mod:`modora.orm.formulas`) is a stored computed field whose
  results the flush merges into the column (:func:`merge_results`); a live one is computed
  when read;
* files are attachments, and lists are read through the link of the other model;
* the registry keeps the fields of every model in step with the table through a stamp
  (``sys_registry_signal`` row 5) bumped when a definition changes: :func:`sync` compares
  it with the stamp the registry was last synced at and installs the new definitions in
  place (:func:`install`), so other processes pick them up on their next request.
"""

from __future__ import annotations

import hashlib
import re
import weakref
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from dataclasses import field as part
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa

from modora.exceptions import UserError, ValidationError
from modora.orm import fields as f
from modora.orm.commands import normalize_commands
from modora.orm.formulas import FIELD_KINDS, Formula, FormulaError, Kind, compile_formula
from modora.tools.i18n import _

if TYPE_CHECKING:
    from modora.db import Cursor
    from modora.orm.models import BaseModel
    from modora.orm.registry import Registry

COLUMN = "custom"
"""The JSON column holding the custom values of a record."""

PREFIX = "custom_"
"""Custom field names start with this prefix."""

KINDS: dict[str, tuple[type[f.Field[Any]], dict[str, Any]]] = {
    "char": (f.Char, {}),
    "text": (f.Text, {}),
    "html": (f.Html, {}),
    "integer": (f.Integer, {}),
    "number": (f.Float, {}),
    "monetary": (f.Monetary, {}),
    "boolean": (f.Boolean, {}),
    "date": (f.Date, {}),
    "datetime": (f.Datetime, {}),
    "selection": (f.Selection, {}),
    "email": (f.Char, {"widget": "email"}),
    "phone": (f.Char, {"widget": "phone"}),
    "url": (f.Char, {"widget": "url"}),
    "binary": (f.Binary, {"attachment": True}),
    "image": (f.Binary, {"attachment": True, "widget": "image"}),
    "many2one": (f.Many2one, {}),
    "many2many": (f.Many2many, {}),
    "one2many": (f.One2many, {}),
}
"""``sys.custom_field`` kinds → the field and its arguments; ``related`` takes those of the
field it shows."""

RELATED = "related"
RELATIONS = frozenset({"many2one", "many2many", "one2many"})
TYPES = frozenset(cls.type for cls, _args in KINDS.values())
"""Field types a custom field may have."""

FORMULA_KINDS = frozenset(
    {"char", "text", "integer", "number", "monetary", "boolean", "date", "datetime", "email",
     "phone", "url", "selection", "many2one"}
)  # fmt: skip
"""Kinds whose value may be computed by a formula."""

UNIQUE_KINDS = frozenset(
    {"char", "integer", "number", "date", "datetime", "email", "phone", "url", "selection",
     "many2one"}
)  # fmt: skip
INDEXED_KINDS = UNIQUE_KINDS | {"monetary", "boolean"}
DEFAULT_KINDS = FORMULA_KINDS - {"many2one"}
TEXT_DEFAULTS = DEFAULT_KINDS - {"integer", "number", "monetary", "boolean", "date", "datetime"}
"""Kinds whose default is what it says, and a formula only after ``=``."""

_LIVE = frozenset({"binary", "one2many", "many2many"})  # read through a link, never stored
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
    inverse: str | None = None
    related: str | None = None
    currency: str | None = None
    formula: str | None = None
    live: bool = False
    required: bool = False
    readonly: bool = False
    unique: bool = False
    default: str | None = None
    groups: str | None = None

    @property
    def key(self) -> tuple[str, str]:
        return self.model, self.name

    @property
    def computed(self) -> bool:
        return bool(self.formula) or self.kind == RELATED


@dataclass(frozen=True)
class Built:
    """The field ``made`` from a definition, or ``None``. ``problem``: why it does not work as
    defined."""

    definition: Definition
    made: Any
    problem: str | None = None
    target: Any = None
    """What the field took from another one (the field a path ends in)."""


@dataclass
class Custom:
    """The custom fields of a registry, replaced as a whole by :func:`install`."""

    built: dict[tuple[str, str], Built] = part(default_factory=dict)
    keyed: dict[str, tuple[f.Field[Any], ...]] = part(default_factory=dict)
    """Per model, the fields whose values are entered into ``custom``."""
    results: dict[str, tuple[f.Field[Any], ...]] = part(default_factory=dict)
    """Per model, the stored formulas."""
    computed: dict[str, frozenset[str]] = part(default_factory=dict)
    """Per model, the names of all fields with a formula."""
    required: dict[str, tuple[f.Field[Any], ...]] = part(default_factory=dict)


def valid_name(name: str) -> bool:
    """Whether ``name`` is a valid custom field name (``custom_`` + lowercase identifier)."""
    return bool(_NAME.match(name)) and len(name) <= 63


# ---------------------------------------------------------------- values
def to_json(field: f.Field[Any], value: Any) -> Any:
    """A cache value of custom field ``field`` → its JSON value (``None``: no value)."""
    if field.type == "boolean":
        return None if value is None else bool(value)
    if value is None or value is False:
        return None
    if field.type == "many2one":
        return value if isinstance(value, int) else getattr(value, "id", None) or None
    if field.type == "many2many":
        return [i for i in value if type(i) is int] or None
    if isinstance(value, datetime):
        return value.replace(microsecond=0).isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    if field.type in ("float", "monetary"):
        return float(value)
    return value


def from_json(field: f.Field[Any], value: Any) -> Any:
    """A JSON value of custom field ``field`` → its cache value."""
    if value is None:
        return field.null() if field.type != "boolean" else False
    try:
        if field.type == "date":
            return date.fromisoformat(str(value)[:10])
        if field.type == "datetime":
            return datetime.fromisoformat(str(value))
        if field.type in ("float", "monetary"):
            return float(value)
        if field.type == "integer":
            return int(value)
        if field.type == "boolean":
            return bool(value)
        if field.type == "many2one":
            return int(value) or None
        if field.type == "many2many":
            return tuple(int(i) for i in value)
    except (TypeError, ValueError):
        return field.null()
    return value


def sql_value(field: f.Field[Any], column: Any) -> Any:
    """The SQL value of custom field ``field`` in ``column`` (the ``custom`` column of a table
    or alias): the key's text, number, boolean or integer."""
    item = column[field.name]
    if field.type in ("float", "monetary"):
        return item.as_float()
    if field.type in ("many2one", "integer"):
        return item.as_integer()
    if field.type == "boolean":
        return item.as_boolean()
    return item.as_string()


def linked_ids(field: f.Field[Any], alias: Any, name: str, dialect: str, targets: Any) -> Any:
    """The condition that one of the ids in the list ``field`` of ``alias`` is in the query
    ``targets``."""
    if dialect == "postgresql":
        item = alias.c[COLUMN][field.name]
        each = sa.func.jsonb_array_elements_text(item).table_valued("value", name=name)
        value = sa.cast(each.c.value, sa.Integer)
    else:
        path = f'$."{field.name}"'
        each = sa.func.json_each(alias.c[COLUMN], path).table_valued("value", name=name)
        value = each.c.value
    return sa.exists(sa.select(sa.literal(1)).select_from(each).where(value.in_(targets)))


def records_linking(field: f.Field[Any], model: BaseModel, ids: Sequence[int]) -> list[int]:
    """The records of ``model`` whose keyed link ``field`` holds one of ``ids``."""
    table = model._sa_table
    if field.type == "many2one":
        where = sql_value(field, table.c[COLUMN]).in_(list(ids))
    else:
        cotable = model.pool[field.comodel_name]._sa_table
        targets = sa.select(cotable.c.id).where(cotable.c.id.in_(list(ids)))
        where = linked_ids(field, table, "links", model.env.cr.dialect, targets)
    return list(model.env.cr.execute(sa.select(table.c.id).where(where)).scalars().all())


def compute(records: BaseModel) -> None:
    """Cache the keyed fields of ``records`` from their ``custom`` column (values entered in a
    form and not saved stay)."""
    keyed = records.pool.custom.keyed.get(records._name, ())
    if not keyed:
        return
    cache = records.env.transaction.cache
    root = records.sudo()
    rows = [(record._ids[0], record[COLUMN] or {}) for record in root]
    for field in keyed:
        values = [(id_, from_json(field, data.get(field.name))) for id_, data in rows]
        if field.type == "many2one":  # values pointing to deleted records read as empty
            ids = {v for _i, v in values if v}
            if ids:
                alive = set(root.env[field.comodel_name].browse(sorted(ids)).exists().ids)
                values = [(i, v if v in alive else None) for i, v in values]
        elif field.type == "many2many":
            every = sorted({v for _i, found in values for v in found})
            if every:  # those the user may see, in the order of their model
                comodel = records.env[field.comodel_name].with_context(active_test=False)
                order = comodel.search([("id", "in", every)]).ids
                values = [(i, tuple(v for v in order if v in found)) for i, found in values]
        field_cache = cache[field]
        for id_, value in values:
            field_cache.setdefault(id_, value)


def calculate(records: BaseModel, field: f.Field[Any]) -> None:
    """Compute method of the fields with a formula. It reads as superuser: a formula shows
    what its author chose to show."""
    root = records.sudo()
    results = field.formula.evaluate(root)
    convert = _CONVERSIONS.get(field.type)
    if field.type == "monetary" and field not in records.pool.amount_currency:
        currency = _company_currency(root)
        if currency:
            known = [(i, value) for i, value in enumerate(results) if value is not None]
            rounded = currency._round_amounts([value for _i, value in known])
            for (i, _value), value in zip(known, rounded, strict=True):
                results[i] = value
    if field.type == "selection":  # a text that is none of the choices is no value
        choices = {key for key, _label in field.get_values(records)}  # type: ignore[attr-defined]
        results = [value if value in choices else None for value in results]
    for record, value in zip(root, results, strict=True):
        record[field.name] = convert(value) if convert and value is not None else value


def _whole(value: float) -> int:
    from modora.tools.rounding import round_half_up

    return int(round_half_up(value, 0))


def _moment(value: Any) -> Any:
    return value if isinstance(value, datetime) else datetime(value.year, value.month, value.day)


_CONVERSIONS: dict[str, Any] = {
    "integer": _whole, "float": float, "monetary": float, "datetime": _moment,
    "date": lambda value: value.date() if isinstance(value, datetime) else value,
    "char": lambda value: value or None, "text": lambda value: value or None,
    "selection": lambda value: value or None, "boolean": bool,
}  # fmt: skip


def _company_currency(records: BaseModel) -> Any:
    """The currency that amounts without a currency field are rounded to."""
    if "org.company" not in records.pool or "currency_id" not in records.env.company._fields:
        return None
    currency = records.env.company.sudo().currency_id
    return currency if currency and hasattr(currency, "_round_amounts") else None


def _cache_value(field: f.Field[Any], value: Any, record: BaseModel) -> Any:
    """The cache value of what is written to the keyed ``field`` (a link to several records:
    with the commands on ``record`` carried out)."""
    if field.type != "many2many":
        found = field.convert_to_cache(value, record)
        if field.type == "monetary" and found and field not in record.pool.amount_currency:
            currency = _company_currency(record)
            found = currency._round_amounts([found])[0] if currency else found
        return found
    if value is None or value is False:
        value = [("clear", 0, 0)]
    elif hasattr(value, "_ids"):
        value = [("set", 0, list(value._ids))]
    comodel = record.env[field.comodel_name]
    shown = list(record[field.name]._ids) if record._ids else []
    kept = []
    if record._ids:  # links to records the user may not see stay
        raw = from_json(field, (record.sudo()[COLUMN] or {}).get(field.name))
        kept = [i for i in raw if i not in shown]
    for op, id_, payload in normalize_commands(value):
        if op == "create":
            shown.extend(comodel.create([payload])._ids)
        elif op == "update":
            comodel.browse(id_).write(payload)
        elif op in ("delete", "unlink"):
            shown = [i for i in shown if i != id_]
            if op == "delete":
                comodel.browse(id_).unlink()
        elif op == "link":
            shown.append(id_)
        elif op == "clear":
            shown = []
        elif op == "set":
            shown = list(payload)
    return tuple(dict.fromkeys([*kept, *shown]))


def pack(model: BaseModel, vals_list: list[dict[str, Any]]) -> list[dict[f.Field[Any], Any]]:
    """Move the values of keyed fields in ``vals_list`` (of ``create``) into their ``custom``
    value, so they are in the ``INSERT``; returns what to cache for each record."""
    keyed = model.pool.custom.keyed[model._name]
    cached: list[dict[f.Field[Any], Any]] = []
    for vals in vals_list:
        found = {
            x: _cache_value(x, vals.pop(x.name), model) for x in keyed if x.name in vals
        }  # fmt: skip
        cached.append(found)
        data = dict(vals.get(COLUMN) or {})
        for x, value in found.items():
            _put(data, x, value)
        if data or COLUMN in vals:
            vals[COLUMN] = data or None
    return cached


def _put(data: dict[str, Any], field: f.Field[Any], value: Any) -> None:
    value = to_json(field, value)
    if value is None:
        data.pop(field.name, None)
    else:
        data[field.name] = value


def store(records: BaseModel, names: Mapping[str, Any]) -> None:
    """Write the keyed fields among ``names`` on ``records``: their cache, and the ``custom``
    column at the flush. The caller (``write``) tells what depends on them."""
    transaction = records.env.transaction
    fields = [records._fields[name] for name in names]
    links = [x for x in fields if x.type == "many2one" and records.pool.inverse_one2many.get(x)]
    before: dict[Any, dict[Any, Any]] = {}
    for link in links:
        for record in records:
            link.__get__(record)
        before[link] = {i: transaction.cache[link].get(i) for i in records._ids}
    for x in fields:
        if x.type == "many2many":
            values = [_cache_value(x, names[x.name], record) for record in records]
        else:
            values = [_cache_value(x, names[x.name], records)] * len(records)
        transaction.cache[x].update(zip(records._ids, values, strict=True))
    if records._name in records.pool.amounts:
        records._round_amounts([x.name for x in fields])
    keep(records, fields)
    for link, parents in before.items():
        records._update_one2many_caches(link, parents)


def keep(records: BaseModel, fields: Sequence[f.Field[Any]]) -> None:
    """Merge the cached values of ``fields`` into the ``custom`` column of ``records``, which
    the next flush writes."""
    transaction = records.env.transaction
    column = records._fields[COLUMN]
    raw = transaction.cache[column]
    missing = [i for i in records._ids if i not in raw]
    if missing:
        records.sudo().browse(missing)._fetch_field(column)
    for id_ in records._ids:
        if id_ not in raw:
            continue  # deleted meanwhile
        old = raw[id_] or {}
        data = dict(old)
        for x in fields:
            values = transaction.cache[x]
            if id_ in values:
                _put(data, x, values[id_])
        if data != old:
            raw[id_] = data or None
            transaction.dirty[column].add(id_)


def merge_results(records: BaseModel, wanted: set[Any] | None) -> bool:
    """Before a flush: put the results of stored formulas into the ``custom`` column. Returns
    whether there were any."""
    transaction = records.env.transaction
    found: dict[int, list[f.Field[Any]]] = defaultdict(list)
    for x in records.pool.custom.results.get(records._name, ()):
        dirty = transaction.dirty.get(x)
        if not dirty:
            continue
        targets = set(dirty) if wanted is None else dirty & wanted
        for id_ in targets:
            found[id_].append(x)
        dirty.difference_update(targets)
        if not dirty:
            del transaction.dirty[x]
    groups: dict[tuple[f.Field[Any], ...], list[int]] = defaultdict(list)
    for id_, fields in found.items():
        groups[tuple(fields)].append(id_)
    every = records.browse(found)
    for fields, ids in groups.items():
        keep(records.browse(ids).with_prefetch(every._ids), fields)
    return bool(found)


def fetch(records: BaseModel, fields: Sequence[f.Field[Any]]) -> None:
    """Load stored formulas of ``records`` into the cache, from their ``custom`` column."""
    transaction = records.env.transaction
    column = transaction.cache[records._fields[COLUMN]]
    missing = [i for i in records._ids if type(i) is int and i not in column]
    if missing:
        records.browse(missing)._fetch_fields([records._fields[COLUMN]])
    for x in fields:
        cache, pending = transaction.cache[x], transaction.tocompute.get(x, ())
        for id_ in records._ids:
            if id_ in column and id_ not in cache and id_ not in pending:
                cache[id_] = from_json(x, (column[id_] or {}).get(x.name))


def check_values(model: BaseModel, vals_list: Sequence[Mapping[str, Any]], new: bool) -> None:
    """Refuse values of fields with a formula, and (from people: not when the server writes for
    itself) an empty value of a required field."""
    custom = model.pool.custom
    computed = custom.computed.get(model._name)
    if computed:
        for vals in vals_list:
            if given := computed.intersection(vals):
                name = model._fields[min(given)].string
                raise UserError(_("“{field}” is computed and cannot be changed.", field=name))
    required = custom.required.get(model._name)
    if not required or model.env.su:
        return
    shown = [x for x in required if not x.groups or model._user_in_groups(x.groups)]
    for vals in vals_list:
        for x in shown:  # nobody can fill in what they do not see
            if (new or x.name in vals) and _missing(x, vals.get(x.name)):
                raise ValidationError(_("Field '{field}' of {value} is required.", field=x.string,
                                        value=model._description or model._name))  # fmt: skip


def taken_message(field: f.Field[Any]) -> str:
    return _("{field}: another record has this value already.", field=field.string)


def _missing(field: f.Field[Any], value: Any) -> bool:
    if field.type in ("boolean", "integer", "float", "monetary"):
        return value is None or value == ""
    if field.type == "many2many" and isinstance(value, list | tuple):
        return not any(not isinstance(c, list | tuple) or (c[0] not in ("clear", 3, 5) and c[-1])
                       for c in value)  # fmt: skip
    return not value or (isinstance(value, str) and not value.strip())


# ---------------------------------------------------------------- definitions to fields
class _Waits(Exception):
    """A formula reads a custom field that is not made yet."""

    def __init__(self, key: tuple[str, str]) -> None:
        self.key = key


def takes_fields(registry: Registry, model: str | None) -> bool:
    """Whether custom fields can be added to the model."""
    cls = registry.models.get(model or "")
    return cls is not None and not cls._abstract and bool(getattr(cls, "_custom_fields", False))


def takes_links(registry: Registry, model: str | None) -> bool:
    """Whether custom fields may link to the model: those people work with, and users."""
    cls = registry.models.get(model or "")
    if cls is None or cls._abstract or cls._transient:
        return False
    return model == "auth.user" or not str(model).startswith(("sys.", "auth."))


def default_value(definition: Definition) -> Any:
    """The default a definition gives: a value, or a function of the (empty) records for a
    formula. What cannot be a value of the kind is read as a formula, such as ``today + 30``;
    a text is one only after ``=``. Raises :class:`FormulaError`."""
    kind, text = definition.kind, (definition.default or "").strip()
    source = text.removeprefix("=")
    if source == text:
        try:
            return _plain_default(kind, text)
        except ValueError:
            pass
    formula = compile_formula(source, definition.model, lambda _model: {}, alone=True)
    if not holds(definition, formula.kind):
        raise FormulaError(_("it gives {found}.", found=str(formula.kind)))
    choices = dict(definition.selection)

    def default(records: BaseModel) -> Any:
        value = formula.result(records)
        if value is None or (kind == "selection" and value not in choices):
            return None
        zone = records.env.zone  # days are those of the user, times are kept in UTC
        if kind == "datetime":
            if not isinstance(value, datetime):
                local = datetime(value.year, value.month, value.day, tzinfo=zone)
                value = local.astimezone(UTC).replace(tzinfo=None)
            return value.replace(microsecond=0)
        if kind == "date" and isinstance(value, datetime):
            return value.replace(tzinfo=UTC).astimezone(zone).date()
        convert = _CONVERSIONS.get(KINDS[kind][0].type)
        return convert(value) if convert else value

    return default


def checked_default(definition: Definition) -> Any:
    """:func:`default_value`, whose error names what was written."""
    try:
        return default_value(definition)
    except FormulaError as problem:
        raise FormulaError(
            _(
                "“{text}” is no default value for this kind of field: {problem}",
                text=definition.default,
                problem=str(problem),
            )
        ) from None


def _plain_default(kind: str, text: str) -> Any:
    """The value ``text`` is for a field of ``kind``. Raises ``ValueError``."""
    if kind == "integer":
        return int(text)
    if kind in ("number", "monetary"):
        return float(text)
    if kind == "boolean":
        if text.lower() not in ("true", "false", "yes", "no", "1", "0"):
            raise ValueError(text)
        return text.lower() in ("true", "yes", "1")
    if kind == "date":
        return f.Date.today if text.lower() == "today" else date.fromisoformat(text)
    if kind == "datetime":
        if text.lower().removesuffix("()") in ("now", "today"):
            return f.Datetime.now
        moment = datetime.fromisoformat(text)
        return moment.astimezone(UTC).replace(tzinfo=None) if moment.tzinfo else moment
    return text


def holds(definition: Definition, kind: Kind) -> bool:
    """Whether the field can have what a formula of ``kind`` gives."""
    if kind.name == "empty":
        return True
    if definition.kind == "many2one":
        return kind == Kind("record", definition.relation)
    wanted = FIELD_KINDS[KINDS[definition.kind][0].type]
    return kind == wanted or {kind.name, wanted.name} == {"date", "datetime"}


class _Builder:
    """Makes the fields of a set of definitions, on the models as they are; nothing in the
    registry changes. ``old`` fields whose definition did not change are taken over."""

    def __init__(self, registry: Registry, definitions: Iterable[Definition]) -> None:
        self.registry = registry
        self.old = registry.custom.built
        self.done: dict[tuple[str, str], Built] = {}
        self.fields: dict[str, dict[str, f.Field[Any]]] = {}
        self.waiting = {
            d.key: d for d in definitions if takes_fields(registry, d.model)
        }  # (the model of others went away with its module)

    def fields_of(self, model: str) -> _Known:
        return _Known(self, model)

    def names(self, model: str) -> dict[str, f.Field[Any]]:
        known = self.fields.get(model)
        if known is None:
            cls = self.registry.models[model]
            known = {n: x for n, x in cls._fields.items() if not x.custom}
            self.fields[model] = known
        return known

    def run(self) -> dict[tuple[str, str], Built]:
        # in the end, those that still wait wait for each other: a circle
        blocked: dict[tuple[str, str], tuple[str, str]] = {}
        progress = True
        while progress and self.waiting:
            progress = False
            blocked.clear()
            for key, definition in list(self.waiting.items()):
                try:
                    built = self.build(definition)
                except _Waits as waits:
                    blocked[key] = waits.key
                    continue
                self.finish(built)
                progress = True
        for key, definition in list(self.waiting.items()):
            path = [key]
            while (following := blocked[path[-1]]) not in path:
                path.append(following)
            path.append(following)
            if following == key:
                names = " → ".join(self.label(one, key) for one in path)
                problem = _("The formula goes in a circle: {path}.", path=names)
            else:
                problem = _("“{field}”, which it reads, goes in a circle.",
                            field=self.label(following, key))  # fmt: skip
            self.done[key] = self.broken(definition, problem)
        for key in list(self.waiting):
            self.finish(self.done.pop(key))
        return self.done

    def label(self, key: tuple[str, str], seen_from: tuple[str, str]) -> str:
        definition = self.waiting[key]
        if key[0] == seen_from[0]:
            return definition.string
        model = self.registry.models[key[0]]
        return f"{definition.string} ({model._description or key[0]})"

    def finish(self, built: Built) -> None:
        key = built.definition.key
        self.waiting.pop(key, None)
        old = self.old.get(key)
        if (
            old is not None and old.definition == built.definition
            and old.problem == built.problem and old.target is built.target
        ):  # fmt: skip
            built = old
        self.done[key] = built
        if built.made is not None:
            self.names(key[0])[key[1]] = built.made

    # ------------------------------------------------------------ one field
    def build(self, definition: Definition) -> Built:
        try:
            if definition.kind == RELATED:
                return self.related(definition)
            if definition.formula:
                return self.computed(definition)
            if definition.kind in RELATIONS:
                self.relation(definition)
            self.default(definition)
            return Built(definition, self.make(definition, definition.kind))
        except FormulaError as problem:
            return self.broken(definition, str(problem))

    def broken(self, definition: Definition, problem: str) -> Built:
        """The field without what does not work any more: its values stay, read-only."""
        kind = definition.kind
        if kind == RELATED or kind == "one2many" or (
            kind in RELATIONS and definition.relation not in self.registry
        ):  # fmt: skip
            return Built(definition, None, problem)
        plain = replace(definition, formula=None, required=False, default=None, readonly=True)
        return Built(definition, self.make(plain, kind), problem)

    def relation(self, definition: Definition) -> None:
        registry, relation = self.registry, definition.relation
        if not relation or relation not in registry:
            raise FormulaError(_("Choose the linked model."))
        if definition.kind != "one2many":
            return
        key = (relation, definition.inverse or "")
        if key in self.waiting and key[1] not in self.names(relation):
            raise _Waits(key)
        link = self.names(relation).get(key[1])
        if (
            link is None or link.type != "many2one" or link.comodel_name != definition.model
            or not (link.column or (link.keyed and link.formula is None)) or link.per_company
        ):  # fmt: skip
            raise FormulaError(_("Choose the field of the other model that links to this one."))

    @staticmethod
    def default(definition: Definition) -> None:
        if definition.default:
            checked_default(definition)

    def computed(self, definition: Definition) -> Built:
        if definition.kind not in FORMULA_KINDS:
            raise FormulaError(_("This kind of field cannot have a formula."))
        if definition.kind == "many2one":
            self.relation(definition)
        formula = self.formula(definition, definition.formula or "")
        if not holds(definition, formula.kind):
            raise FormulaError(
                _(
                    "The formula gives {found}, which the field cannot hold.",
                    found=str(formula.kind),
                )
            )
        return Built(definition, self.make(definition, definition.kind, formula=formula))

    def formula(self, definition: Definition, source: str) -> Formula:
        formula = compile_formula(source, definition.model, self.fields_of)
        if formula.today and not definition.live:
            raise FormulaError(
                _(
                    "“today” and “now” change by themselves: such a field is computed when it is "
                    "read, not stored."
                )
            )
        return formula

    def related(self, definition: Definition) -> Built:
        path = (definition.related or "").strip()
        model, target = definition.model, None
        parts = path.split(".") if path else []
        if len(parts) < 2:
            raise FormulaError(_("Choose a field of a linked record, such as customer_id.email."))
        for index, name in enumerate(parts):
            if index and (target is None or not target.relational):
                raise FormulaError(_("“{name}” has no fields.", name=parts[index - 1]))
            if index:
                model = target.comodel_name  # type: ignore[union-attr]
            target = self.fields_of(model).get(name)
            if target is None:
                raise FormulaError(_("There is no field “{name}” here.", name=name))
            if index < len(parts) - 1 and target.type != "many2one":
                raise FormulaError(
                    _("The path goes through links to one record; use a formula for lists.")
                )
        assert target is not None
        if target.private or target.type not in TYPES:
            raise FormulaError(_("The field “{name}” cannot be used in a formula.", name=parts[-1]))
        kind = next(kind for kind, (cls, _args) in KINDS.items() if cls.type == target.type)
        if target.type in _LIVE:
            made = self.make(definition, kind, related=path, target=target)
        else:
            formula = self.formula(definition, path)
            made = self.make(definition, kind, formula=formula, target=target)
        return Built(definition, made, target=target)

    def make(
        self,
        definition: Definition,
        kind: str,
        *,
        formula: Formula | None = None,
        related: str | None = None,
        target: f.Field[Any] | None = None,
    ) -> f.Field[Any]:
        """The field of ``definition``, set up; ``target`` is the field it shows."""
        field_cls, given = KINDS[kind]
        args: dict[str, Any] = {"string": definition.string, "custom": True, **given}
        if definition.help:
            args["help"] = definition.help
        if definition.groups:
            args["groups"] = definition.groups
        if definition.readonly:
            args["readonly"] = True
        if kind == "selection":
            args["selection"] = list(definition.selection)
        if kind in RELATIONS:
            args["comodel_name"] = definition.relation
        if kind == "one2many":
            args["inverse_name"] = definition.inverse
        if kind == "monetary":
            args["currency_field"] = self.currency(definition)
        if formula is not None or related:
            args.pop("readonly", None)
            args.pop("attachment", None)
            args.update({"formula": formula, "live": definition.live} if formula else {})
            if related:
                args["related"] = related
        else:
            if definition.default and kind in DEFAULT_KINDS:
                args["default"] = default_value(definition)
            args["copy"] = not definition.unique
        if target is not None:
            args["widget"] = target.widget or args.get("widget")
            if target.relational:
                args["comodel_name"] = target.comodel_name
            if target.type == "selection":
                comodel = target.model_name
                args["selection"] = lambda model: target.get_values(model.env[comodel])  # type: ignore[attr-defined]
        cls = self.registry.models[definition.model]
        made = f.Field.merge([field_cls(**args)])
        made.setup_base(cls, definition.name)
        if related and target is not None:
            made.follow(target)
        made.required = definition.required and formula is None and not related
        made.module = None
        made._setup_done = True
        return made

    def currency(self, definition: Definition) -> str | None:
        """The field naming the currency of an amount, if the model has one."""
        for name in (definition.currency, "currency_id"):
            link = self.names(definition.model).get(name or "")
            if name and link is None and (definition.model, name) in self.waiting:
                raise _Waits((definition.model, name))
            comodel = self.registry.models.get(link.comodel_name or "") if link else None
            if link is not None and hasattr(comodel, "_round_amounts"):
                return name
        return None


class _Known(Mapping[str, Any]):
    """The fields of a model for a formula: asking for a custom field that is not made yet
    puts the formula off."""

    def __init__(self, builder: _Builder, model: str) -> None:
        self.builder, self.model = builder, model

    def _fields(self) -> dict[str, f.Field[Any]]:
        return self.builder.names(self.model) if self.model in self.builder.registry else {}

    def __getitem__(self, name: str) -> Any:
        fields = self._fields()
        if name not in fields and (self.model, name) in self.builder.waiting:
            raise _Waits((self.model, name))
        return fields[name]

    def __iter__(self) -> Any:
        return iter(self._fields())

    def __len__(self) -> int:
        return len(self._fields())

    def __contains__(self, name: object) -> bool:
        return name in self._fields() or (self.model, name) in self.builder.waiting


def build(registry: Registry, definitions: Iterable[Definition]) -> dict[tuple[str, str], Built]:
    """The fields ``definitions`` make on the models of ``registry``, which stays as it is."""
    return _Builder(registry, definitions).run()


def install(registry: Registry, definitions: Iterable[Definition]) -> None:
    """Make the custom fields of the registry's models exactly ``definitions``. Unchanged
    fields are kept; the field mappings of the models and the registry's maps are replaced as
    a whole, from those without custom fields, so threads reading them see either the old or
    the new set."""
    with registry.lock:
        ordered = sorted(definitions, key=lambda d: d.sequence)  # stable
        built = build(registry, ordered)
        old = registry.custom.built
        shown = {d.key: built[d.key] for d in ordered if d.key in built}
        if list(shown) == list(old) and all(shown[key] is old[key] for key in shown):
            return
        custom = Custom(shown)
        by_model: dict[str, list[f.Field[Any]]] = defaultdict(list)
        for key, one in shown.items():
            if one.made is not None:
                by_model[key[0]].append(one.made)
        touched = {key[0] for key in [*shown, *old]}
        fields: dict[str, dict[str, f.Field[Any]]] = {}
        for name in touched:
            cls = registry.models[name]
            mine = by_model.get(name, [])
            fields[name] = {
                **{n: x for n, x in cls._fields.items() if not x.custom},
                **{x.name: x for x in mine},
            }
            custom.keyed[name] = tuple(x for x in mine if x.keyed and x.formula is None)
            custom.results[name] = tuple(x for x in mine if x.keyed and x.formula is not None)
            custom.computed[name] = frozenset(x.name for x in mine if x.formula is not None)
            custom.required[name] = tuple(x for x in mine if x.required)
        for found_by_model in (custom.keyed, custom.results, custom.computed, custom.required):
            for name in [name for name, found in found_by_model.items() if not found]:
                del found_by_model[name]  # type: ignore[arg-type]
        for name in touched:
            cls = registry.models[name]
            for gone in [n for n, x in cls.__dict__.items()
                         if isinstance(x, f.Field) and x.custom and n not in fields[name]]:  # fmt: skip
                delattr(cls, gone)
            for x in by_model.get(name, []):
                if cls.__dict__.get(x.name) is not x:
                    setattr(cls, x.name, x)
            cls._fields = fields[name]
        registry.use_custom(custom, [x for found in by_model.values() for x in found])
        for key in ("views", "http.openapi"):
            registry.cache.pop(key, None)


def reads(registry: Registry, field: f.Field[Any]) -> list[f.Field[Any]]:
    """The fields the custom field ``field`` is computed from, with those on the way there."""
    if field.formula is not None:
        paths = field.formula.depends
    elif field.related:
        related = field.related
        paths = (related if isinstance(related, str) else ".".join(related),)
    else:
        return []
    found: dict[f.Field[Any], None] = {}
    for path in paths:
        cls = registry.models[field.model_name]
        for name in path.split("."):
            step = cls._fields[name]
            found[step] = None
            if step.relational:
                cls = registry.models[step.comodel_name]
    return list(found)


def problems(registry: Registry, definitions: Sequence[Definition]) -> dict[tuple[str, str], str]:
    """What is wrong with each of ``definitions``, on the models as they are."""
    return {key: one.problem for key, one in build(registry, definitions).items() if one.problem}


def read_stamp(cr: Cursor) -> int:
    """The custom field stamp: from the signals read at the start of the request, else from
    the table (one query; registries built by the module loader have it)."""
    signals = getattr(cr, "signals", None)
    if signals is not None:
        return signals.get(_STAMP_ID, 0)
    return _stored_stamp(cr)


def _stored_stamp(cr: Cursor) -> int:
    stmt = sa.select(_SIGNAL.c.sequence).where(_SIGNAL.c.id == _STAMP_ID)
    return int(cr.execute(stmt).scalar() or 0)


def load(registry: Registry, cr: Cursor) -> list[Definition]:
    """The definitions stored in ``sys_custom_field`` (read in ``cr``'s transaction)."""
    if "sys.custom_field" not in registry:
        return []
    table = registry["sys.custom_field"]._sa_table
    rows = cr.execute(
        sa.select(
            table.c.id, table.c.model, table.c.name, table.c.field_type, table.c.string,
            table.c.help, table.c.selection, table.c.relation, table.c.indexed, table.c.sequence,
            table.c.inverse_name, table.c.related, table.c.currency_field, table.c.formula,
            table.c.live, table.c.required, table.c.readonly, table.c.unique,
            table.c.default_value,
        ).order_by(table.c.sequence, table.c.id)
    ).all()  # fmt: skip
    groups = _groups(registry, cr)
    return [
        Definition(
            model=row.model, name=row.name, kind=row.field_type, string=row.string,
            help=row.help or None, selection=parse_selection(row.selection or ""),
            relation=row.relation or None, index=bool(row.indexed), sequence=row.sequence or 10,
            inverse=row.inverse_name or None, related=row.related or None,
            currency=row.currency_field or None, formula=row.formula or None,
            live=bool(row.live), required=bool(row.required), readonly=bool(row.readonly),
            unique=bool(row.unique), default=row.default_value or None,
            groups=groups.get(row.id),
        )
        for row in rows
    ]  # fmt: skip


def _groups(registry: Registry, cr: Cursor) -> dict[int, str]:
    """``{definition id: groups}`` as ``groups=`` takes them, by id: ``"#4,#7"``."""
    field = registry["sys.custom_field"]._fields["group_ids"]
    rel = registry.relation_tables[field.relation]
    mine, group = rel.c[field.column1], rel.c[field.column2]
    found: dict[int, list[str]] = {}
    rows: Any = cr.execute(sa.select(mine, group).order_by(mine, group)).all()
    for id_, group_id in rows:
        found.setdefault(int(id_), []).append(f"#{group_id}")
    return {id_: ",".join(groups) for id_, groups in found.items()}


def sync(registry: Registry, cr: Cursor, stamp: int | None = None) -> None:
    """Install the stored definitions when the stamp (read if not given) moved since the
    registry last synced."""
    if "sys.custom_field" not in registry:
        return
    if stamp is None:
        stamp = read_stamp(cr)
    if stamp == registry.custom_stamp:
        return
    if registry.custom_writer is not None:
        cursor, found = registry.custom_writer
        writer = cursor()
        if writer is not None and not writer.closed and stamp == found:
            return  # what is installed is what that transaction made, and it is at work with it
        registry.custom_writer = None
    install(registry, load(registry, cr))
    registry.custom_stamp = stamp


def reload(registry: Registry, cr: Cursor) -> None:
    """Install the definitions this transaction sees now (it changed them). The other requests
    of this process use them too, and leave them until the transaction ends (its cursor is
    closed, or :func:`release`): then :func:`sync` reads them again."""
    install(registry, load(registry, cr))
    registry.custom_stamp = None
    registry.custom_writer = (weakref.ref(cr), _stored_stamp(cr))


def release(registry: Registry) -> None:
    """The transaction that changed definitions has ended, or is about to be committed."""
    registry.custom_stamp = registry.custom_writer = None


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


def index_name(model: BaseModel | type[BaseModel], name: str, unique: bool = False) -> str:
    """The name of the index of a custom field: 63 characters at most, and its own."""
    text = f"{model._table}__{name}_{'cuniq' if unique else 'cindex'}"
    if len(text) <= 63:
        return text
    digest = hashlib.sha1(text.encode(), usedforsecurity=False).hexdigest()[:8]
    return f"{text[:47]}_{digest}_{'cuniq' if unique else 'cindex'}"[:63]


def create_index_statement(
    model: BaseModel, field: f.Field[Any], unique: bool = False
) -> str | None:
    """The DDL creating the expression index of custom field ``field`` (the expression queries
    use, so the planner matches it); ``None`` where there is none: SQLite only has the unique
    ones."""
    dialect = model.env.cr.dialect
    if dialect != "postgresql" and not unique:
        return None
    column = sa.column(COLUMN, model._sa_table.c[COLUMN].type)
    text = str(
        sql_value(field, column).compile(
            dialect=model.env.cr.connection.dialect, compile_kwargs={"literal_binds": True}
        )
    )
    name = index_name(model, field.name, unique)
    kind = "UNIQUE INDEX" if unique else "INDEX"
    return f'CREATE {kind} IF NOT EXISTS "{name}" ON "{model._table}" (({text}))'


def drop_index_statement(model: BaseModel, name: str, unique: bool = False) -> str | None:
    """The DDL dropping the expression index of custom field ``name``."""
    if model.env.cr.dialect != "postgresql" and not unique:
        return None
    return f'DROP INDEX IF EXISTS "{index_name(model, name, unique)}"'


def repeated_values(model: BaseModel, field: f.Field[Any], limit: int = 3) -> list[Any]:
    """Values of the custom field ``field`` that more than one record has."""
    value = sql_value(field, model._sa_table.c[COLUMN])
    stmt = (
        sa.select(value).where(value.is_not(None)).group_by(value)
        .having(sa.func.count() > 1).limit(limit)
    )  # fmt: skip
    return list(model.env.cr.execute(stmt).scalars().all())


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
