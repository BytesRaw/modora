# SPDX-License-Identifier: Apache-2.0
"""The registry: concrete model classes composed for one database.

Model *definitions* (classes in addon code) are shared by every database. A
:class:`Registry` takes the definitions of the modules installed in one database, in
dependency order, and composes one concrete class per model::

    shop.order = type("shop.order", (loyalty_def, discount_def, shop_def), {...})

so ``super()`` in an extension calls the previous extension, down to the original model.
Two registries built from different definition lists coexist in one process.
"""

from __future__ import annotations

import functools
import hashlib
import re
import threading
import weakref
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa

from modora.db import Cursor, Database
from modora.orm import custom_fields, events, guards
from modora.orm import fields as f
from modora.orm.duplicates import INDEXED, key_index
from modora.orm.environment import SUPERUSER_ID, Environment
from modora.orm.models import (
    MAGIC_FIELDS,
    MAGIC_LABELS,
    AbstractModel,
    BaseModel,
    Constraint,
    Guard,
    Index,
    Model,
    TransientModel,
)
from modora.orm.search_index import INFO
from modora.tools.filestore import Storage

if TYPE_CHECKING:
    from modora.views import ViewDefinition

__all__ = ["Registry", "ident", "module_of"]

_BASE_CLASSES = frozenset({BaseModel, Model, AbstractModel, TransientModel})
_ONDELETE = {"set null": "SET NULL", "restrict": "RESTRICT", "cascade": "CASCADE"}
_SQLITE_UNIQUE = re.compile(r"UNIQUE constraint failed: (.+)$")
_SQLITE_INDEX = re.compile(r"index '([^']+)'")
_FIELD_MAPS = ("amounts", "amount_currency", "inverse_one2many", "fields_referencing",
               "field_triggers", "field_computed", "constraint_messages")  # fmt: skip


def ident(name: str) -> str:
    """A SQL identifier of at most 63 characters (PostgreSQL's limit), stable for a name."""
    if len(name) <= 63:
        return name
    digest = hashlib.sha1(name.encode(), usedforsecurity=False).hexdigest()[:8]
    return f"{name[:54]}_{digest}"


def _as_list(value: str | Sequence[str] | None) -> list[str]:
    if not value:
        return []
    return [value] if isinstance(value, str) else list(value)


class Registry(Mapping[str, type[BaseModel]]):
    """Concrete model classes, table metadata and dependency data for one database."""

    def __init__(
        self,
        database: Database,
        definitions: Sequence[type[BaseModel]],
        *,
        modules: Sequence[str] = (),
        data_dir: str | Path | None = None,
        storage: Storage | None = None,
    ) -> None:
        self.database = database
        self.modules: tuple[str, ...] = tuple(modules)
        """Names of the modules the registry was composed from, in load order."""
        self.data_dir: Path | None = Path(data_dir) if data_dir is not None else None
        """Folder for runtime files; ``None``: not configured."""
        self.storage: Storage = storage or Storage(self.data_dir)
        """Where the files of attachments are."""
        self.allow_scripts = False
        """Whether scripts written in the client run (the server option ``allow_scripts``)."""
        self.models: dict[str, type[BaseModel]] = {}
        self.metadata = sa.MetaData()
        self.relation_tables: dict[str, sa.Table] = {}
        self.field_triggers: dict[
            f.Field[Any], list[tuple[f.Field[Any], tuple[f.Field[Any], ...]]]
        ] = {}
        self.field_computed: dict[f.Field[Any], list[f.Field[Any]]] = {}
        self.inverse_one2many: dict[f.Field[Any], list[f.Field[Any]]] = {}
        self.amounts: dict[str, dict[str, list[f.Field[Any]]]] = {}
        """``{model: {currency field: [amounts rounded to that currency]}}``."""
        self.amount_currency: dict[f.Field[Any], f.Field[Any]] = {}
        """The currency field of each of these amounts, when both have one value per record."""
        self.many2many_inverses: dict[f.Field[Any], list[f.Field[Any]]] = {}
        self.fields_referencing: dict[str, list[f.Field[Any]]] = {}
        self.delegated_fields: dict[tuple[str, str], set[str]] = {}
        self.constraint_methods: dict[str, list[tuple[str, tuple[str, ...]]]] = {}
        self.onchange_methods: dict[str, dict[str, list[str]]] = {}
        self.constraint_messages: dict[str, Any] = {}
        """By constraint name; a function makes that of a custom field."""
        self.unique_indexes: list[tuple[str, tuple[str, ...], str | None]] = []
        self.views: dict[str, ViewDefinition] = {}
        """The ``@view`` methods of the models, by external id (:mod:`modora.views`)."""
        self.lock = threading.RLock()
        self.sequence = 0
        self.custom = custom_fields.Custom()
        """The custom fields installed on the models (:mod:`modora.orm.custom_fields`)."""
        self.custom_stamp: int | None = None
        """The custom field stamp the registry was last synced at (``None``: never)."""
        self.custom_writer: tuple[weakref.ref[Cursor], int] | None = None
        """The transaction that is changing custom fields, and the stamp it found."""
        self.followed: frozenset[str] = frozenset()
        """Models whose changes are told to the clients showing them (events.record_change)."""
        self.event_interest: dict[str, Any] = {}
        """What each model records as events (:mod:`modora.orm.events`)."""
        self.events_stamp: int | None = None
        """The subscription stamp the registry was last synced at (``None``: never)."""
        self.views_stamp = 0
        """The stamp of stored views the cached combined views were read at."""
        self.loader: Any = None
        """The :class:`~modora.modules.Loader` that built the registry (``None`` for registries
        composed by hand): code that installs modules at runtime goes through it."""
        self.cache: dict[str, Any] = {}
        """Data derived from the registry and built on first use (HTTP routes, the OpenAPI
        document …); it is dropped with the registry when modules change."""
        self.sql_aliases: dict[tuple[str, str], Any] = {}
        """Table aliases by (table, alias name), built once: SQLAlchemy expressions are
        immutable, and building an alias copies every column of its table."""
        self._compose(definitions)
        self._setup()
        self._own_maps = {name: getattr(self, name) for name in _FIELD_MAPS}
        """The maps between fields without the custom ones (:meth:`use_custom`)."""
        self.followed = events.followed(self.models)

    @classmethod
    def build(
        cls, database: Database | str, definitions: Sequence[type[BaseModel]], **kwargs: Any
    ) -> Registry:
        """Compose a registry for ``database`` (a :class:`Database` or a URL)."""
        if isinstance(database, str):
            database = Database(database)
        return cls(database, definitions, **kwargs)

    # ------------------------------------------------------------ mapping protocol
    def __getitem__(self, model_name: str) -> type[BaseModel]:
        try:
            return self.models[model_name]
        except KeyError:
            raise KeyError(f"unknown model {model_name!r}") from None

    def __iter__(self) -> Iterator[str]:
        return iter(self.models)

    def __len__(self) -> int:
        return len(self.models)

    def __contains__(self, model_name: object) -> bool:
        return model_name in self.models

    def __repr__(self) -> str:
        return f"<Registry {self.database.name} ({len(self.models)} models)>"

    # ------------------------------------------------------------ transactions
    def cursor(self, *, immediate: bool = False) -> Cursor:
        """A new cursor on the database, attached to this registry (``immediate``: see
        :meth:`modora.db.Database.cursor`)."""
        cr = self.database.cursor(immediate=immediate)
        cr.registry = self
        return cr

    def attach(self, cr: Cursor) -> None:
        """Use this registry for the rest of ``cr``'s transaction (pending writes are flushed)."""
        if cr.transaction is not None:
            cr.transaction.flush()
        cr.registry = self
        cr.transaction = None

    @contextmanager
    def environment(
        self, uid: int = SUPERUSER_ID, context: Mapping[str, Any] | None = None, su: bool = True
    ) -> Iterator[Environment]:
        """An environment on a new cursor; commits on success, rolls back on error."""
        with self.cursor() as cr:
            yield Environment(cr, uid, context, su)

    def sync_schema(self, cr: Cursor | None = None) -> list[str]:
        """Create or alter tables to match the models; returns the DDL statements run."""
        from modora.orm.schema import sync_schema

        if cr is not None:
            return sync_schema(self, cr)
        with self.cursor() as own:
            return sync_schema(self, own)

    # ------------------------------------------------------------ composition
    def _compose(self, definitions: Sequence[type[BaseModel]]) -> None:
        defs: dict[str, list[type[BaseModel]]] = {}
        parents: dict[str, list[str]] = {}
        for definition in definitions:
            if not (isinstance(definition, type) and issubclass(definition, BaseModel)):
                raise TypeError(f"not a model definition: {definition!r}")
            if definition in _BASE_CLASSES:
                raise TypeError(f"{definition.__name__} is a base class, not a model definition")
            own = definition.__dict__
            name = own.get("_name") or None
            inherit = _as_list(own.get("_inherit"))
            if name is None:
                if not inherit:
                    raise TypeError(f"{definition.__qualname__}: set _name or _inherit")
                name = inherit[0]
                if name not in defs:
                    raise TypeError(
                        f"{definition.__qualname__}: cannot extend unknown model {name!r}"
                    )
            elif name in defs and name not in inherit:
                raise TypeError(
                    f"{definition.__qualname__}: model {name!r} is already defined; "
                    f"use _inherit = {name!r} to extend it"
                )
            elif name not in defs and name in inherit:
                raise TypeError(f"{definition.__qualname__}: cannot extend unknown model {name!r}")
            defs.setdefault(name, []).append(definition)
            model_parents = parents.setdefault(name, [])
            for parent in inherit:
                if parent != name and parent not in model_parents:
                    model_parents.append(parent)
            for parent in own.get("_inherits", {}) or {}:
                if parent not in model_parents:
                    model_parents.append(parent)

        building: set[str] = set()

        def build(name: str) -> type[BaseModel]:
            if name in self.models:
                return self.models[name]
            if name in building:
                raise TypeError(f"circular inheritance involving {name!r}")
            if name not in defs:
                raise TypeError(f"unknown parent model {name!r}")
            building.add(name)
            inherits_parents = set()
            for definition in defs[name]:
                inherits_parents.update(definition.__dict__.get("_inherits", {}) or {})
            for parent in parents[name]:
                build(parent)
            first = defs[name][0]
            bases = [*reversed(defs[name])]
            bases += [self.models[p] for p in parents[name] if p not in inherits_parents]
            attrs: dict[str, Any] = {
                "__module__": first.__module__,
                "__qualname__": name,
                "__slots__": (),
                "_name": name,
                "_abstract": first._abstract,
                "_transient": first._transient,
                "_virtual": first._virtual,
                "_definitions": tuple(defs[name]),
                "_module": first.__dict__.get("_module") or module_of(first),
            }
            cls = type(name, tuple(bases), attrs)
            # only the model's own definitions name its table (not a mixin it inherits)
            own_table = next(
                (d.__dict__["_table"] for d in defs[name] if d.__dict__.get("_table")), ""
            )
            cls._table = own_table or name.replace(".", "_")
            cls.pool = self
            self.models[name] = cls
            building.discard(name)
            return cls

        for name in defs:
            build(name)

    def _setup(self) -> None:
        models = self.models
        for cls in models.values():
            self._setup_fields(cls)
        for cls in models.values():
            if not cls._rec_name and "name" in cls._fields:
                cls._rec_name = "name"
        for cls in models.values():
            for field in cls._fields.values():
                field.setup_full(cls, self)
        for cls in models.values():
            if not cls._abstract and not cls._virtual:
                self._build_table(cls)
        self._setup_amounts()
        self._setup_relations()  # before the queries, which may join them
        for cls in models.values():
            if cls._virtual:
                self._build_query(cls)
        for cls in models.values():
            self._setup_methods(cls)
            self._wrap_create(cls)
        self._setup_triggers()
        from modora.views import collect_views

        self.views = collect_views(self)

    def use_custom(self, custom: Any, fields: Sequence[f.Field[Any]]) -> None:
        """Take ``fields``, all custom fields of the models, into the maps between fields.
        The maps are replaced: a thread that reads one sees either all or none of it."""
        own = self._own_maps
        amounts = {
            model: {name: list(found) for name, found in by_name.items()}
            for model, by_name in own["amounts"].items()
        }
        currencies = dict(own["amount_currency"])
        inverses = {key: list(found) for key, found in own["inverse_one2many"].items()}
        referencing = {key: list(found) for key, found in own["fields_referencing"].items()}
        triggers = {key: list(found) for key, found in own["field_triggers"].items()}
        computed = dict(own["field_computed"])
        messages = dict(own["constraint_messages"])
        for field in fields:
            cls = self.models[field.model_name]
            if field.type == "monetary" and (name := field.currency_field):  # type: ignore[attr-defined]
                currency = cls._fields[name]
                amounts.setdefault(cls._name, {}).setdefault(name, []).append(field)
                if not currency.per_company:
                    currencies[field] = currency
            if field.relational and not field.related and field.formula is None:
                referencing.setdefault(field.comodel_name, []).append(field)
                if field.type == "one2many":
                    inverse = self.models[field.comodel_name]._fields[field.inverse_name]
                    inverses.setdefault(inverse, []).append(field)
            if field.compute == "_compute_custom_fields":
                computed[field] = list(custom.keyed[cls._name])
            for path in field.depends if field.compute else ():
                chain = self._resolve_path(cls, path, field)
                for index, dependency in enumerate(chain):
                    entry = (field, tuple(chain[:index]))
                    if dependency.name != "id" and entry not in triggers.get(dependency, ()):
                        triggers.setdefault(dependency, []).append(entry)
            index = custom_fields.index_name(cls, field.name, unique=True)
            messages[index] = functools.partial(custom_fields.taken_message, field)
        self.amounts, self.amount_currency = amounts, currencies
        self.inverse_one2many, self.fields_referencing = inverses, referencing
        self.field_triggers, self.field_computed = triggers, computed
        self.constraint_messages = messages
        self.custom = custom

    def _setup_amounts(self) -> None:
        """The ``Monetary`` fields to round, by the field naming their currency. Those with
        ``digits`` have their own precision, and related ones are rounded where they come from.
        A currency model rounds with ``_round_amounts(values)``."""
        for cls in self.models.values():
            found: dict[str, list[f.Field[Any]]] = {}
            for field in cls._fields.values():
                if not isinstance(field, f.Monetary) or field.digits or field.related:
                    continue
                currency = cls._fields.get(field.currency_field or "currency_id")
                comodel = self.models.get(currency.comodel_name) if currency is not None else None
                if currency is not None and hasattr(comodel, "_round_amounts"):
                    found.setdefault(currency.name, []).append(field)
                    if not field.per_company and not currency.per_company:
                        self.amount_currency[field] = currency
            if found and not cls._abstract:
                self.amounts[cls._name] = found

    def _setup_fields(self, cls: type[BaseModel]) -> None:
        templates: dict[str, list[f.Field[Any]]] = {}
        for klass in reversed(cls.__mro__[1:]):
            for attr, value in klass.__dict__.items():
                if isinstance(value, f.Field):
                    templates.setdefault(attr, []).append(value)
        if not cls._abstract and cls._log_access:
            user_model = "auth.user" in self.models
            for name in MAGIC_FIELDS:
                if name in templates:
                    continue
                if name.endswith("_uid"):
                    template: f.Field[Any] = (
                        f.Many2one("auth.user", readonly=True, ondelete="set null")
                        if user_model
                        else f.Integer(readonly=True)
                    )
                else:
                    template = f.Datetime(readonly=True)
                template._args["copy"] = False
                template._args["string"] = MAGIC_LABELS[name]
                templates[name] = [template]
        if getattr(cls, "_custom_fields", False) and "custom" not in templates:
            templates["custom"] = [
                f.Json(  # private: some of its values may be hidden from some groups
                    string="Custom fields",
                    private=True,
                    prefetch=True,
                    copy=False,
                    help="Values of the custom fields (sys.custom_field).",
                )
            ]
        for parent, link in (cls._inherits or {}).items():
            if link not in templates:
                raise TypeError(
                    f"{cls._name}: _inherits needs a Many2one field {link!r} to {parent}"
                )
            delegated: set[str] = set()
            for name, parent_field in self.models[parent]._fields.items():
                if name in templates or name in ("id", "display_name", *MAGIC_FIELDS):
                    continue
                args: dict[str, Any] = {
                    "related": f"{link}.{name}",
                    "readonly": False,
                    "copy": parent_field.copy and not parent_field.type.endswith("2many"),
                    "string": parent_field.string,
                }
                proxy = type(parent_field).__new__(type(parent_field))
                proxy._args = args
                templates[name] = [proxy]
                delegated.add(name)
            self.delegated_fields[(cls._name, link)] = delegated
        links = set((cls._inherits or {}).values())
        owners = self._field_owners(cls)
        fields: dict[str, f.Field[Any]] = {}
        for name, field_templates in templates.items():
            field = f.Field.merge(field_templates)
            field.setup_base(cls, name)
            field.module = owners.get(name, cls._module)
            if name in links:
                field.copy = False  # a copy gets its own parent record
            setattr(cls, name, field)
            fields[name] = field
        cls._fields = fields

    def _field_owners(self, cls: type[BaseModel]) -> dict[str, str | None]:
        """Field name → the module whose definition brought the field to the model first."""
        owners: dict[str, str | None] = {}
        for definition in cls._definitions:
            module = definition.__dict__.get("_module") or module_of(definition)
            own = definition.__dict__
            names = [attr for attr, value in own.items() if isinstance(value, f.Field)]
            for parent in [*_as_list(own.get("_inherit")), *(own.get("_inherits") or {})]:
                if parent != cls._name and parent in self.models:
                    names.extend(self.models[parent]._fields)
            for name in names:
                owners.setdefault(name, module)
        return owners

    def _build_query(self, cls: type[BaseModel]) -> None:
        """The query of a :class:`~modora.orm.models.QueryModel` in the place of its table."""
        tables = {name: other.__dict__["_sa_table"] for name, other in self.models.items()
                  if "_sa_table" in other.__dict__}  # fmt: skip
        query = cls._query(tables).subquery(cls._table)  # type: ignore[attr-defined]
        wanted = {"id", *(name for name, field in cls._fields.items() if field.column)}
        if missing := wanted - set(query.c.keys()):
            raise TypeError(f"{cls._name}: the query selects no {', '.join(sorted(missing))}")
        cls._sa_table = query

    def _build_table(self, cls: type[BaseModel]) -> None:
        table_name = cls._table
        columns: list[Any] = [sa.Column("id", sa.Integer, primary_key=True, autoincrement=True)]
        indexes: list[tuple[str, list[str], bool, str | None]] = []
        for field in cls._fields.values():
            if not field.column:
                continue
            args: list[Any] = []
            if field.type == "many2one" and not field.per_company:
                cotable = self.models[field.comodel_name]._table
                args.append(
                    sa.ForeignKey(
                        f"{cotable}.id",
                        ondelete=_ONDELETE[field.ondelete],
                        name=ident(f"{table_name}_{field.name}_fkey"),
                    )
                )
            column = field.sa_column()
            columns.append(
                sa.Column(
                    column.name, column.type, *args, nullable=column.nullable, info=column.info
                )
            )
            if field.index:
                indexes.append(
                    (ident(f"{table_name}__{field.name}_index"), [field.name], False, None)
                )
        constraints: list[Any] = []
        guarded: list[guards.Spec] = []
        seen: set[str] = set()
        for klass in cls.__mro__:
            for attr, value in klass.__dict__.items():
                if attr in seen or not isinstance(value, Constraint | Guard | Index):
                    continue
                seen.add(attr)
                name = ident(f"{table_name}_{attr.lstrip('_')}")
                if isinstance(value, Guard):
                    name = ident(f"{table_name}_{attr.lstrip('_')}_guard")
                    condition, named = guards.expand(value.condition)
                    for column_name in named:
                        if column_name not in cls._fields or not cls._fields[column_name].column:
                            raise TypeError(
                                f"{cls._name}.{attr}: {column_name!r} is not a stored column"
                            )
                    guarded.append(guards.Spec(name, value.operations, condition))
                    self.constraint_messages[name] = value.message
                elif isinstance(value, Constraint):
                    constraints.append(sa.CheckConstraint(value.check, name=name))
                    if value.message:
                        self.constraint_messages[name] = value.message
                else:
                    for column_name in value.columns:
                        if column_name not in cls._fields or not (
                            cls._fields[column_name].column or column_name == "id"
                        ):
                            raise TypeError(
                                f"{cls._name}.{attr}: {column_name!r} is not a stored column"
                            )
                    indexes.append((name, list(value.columns), value.unique, value.where))
                    if value.unique:
                        self.unique_indexes.append(
                            (table_name, tuple(value.columns), value.message)
                        )
                        if value.message:
                            self.constraint_messages[name] = value.message
        table = sa.Table(table_name, self.metadata, *columns, *constraints)
        for name, column_names, unique, where in indexes:
            kwargs: dict[str, Any] = {}
            if where:
                kwargs = {"sqlite_where": sa.text(where), "postgresql_where": sa.text(where)}
            sa.Index(name, *(table.c[c] for c in column_names), unique=unique, **kwargs)
        for name, kind in cls._duplicate_keys.items():
            field = cls._fields.get(name)
            if kind in INDEXED and field is not None and field.column:
                key_index(ident(f"{table_name}__{name}_key_index"), kind, table.c[name])
        searched = tuple(cls._search_fields)
        for name in searched:
            field = cls._fields.get(name)
            if field is None or not field.column or field.type not in ("char", "text") or (
                field.translate or field.per_company
            ):  # fmt: skip
                raise TypeError(
                    f"{cls._name}._search_fields: {name!r} is not a stored text column"
                    " (translated and per-company fields cannot be searched)"
                )
        if searched:
            table.info[INFO] = searched
        if guarded:
            table.info[guards.INFO] = tuple(guarded)
        cls._sa_table = table

    def _setup_methods(self, cls: type[BaseModel]) -> None:
        constraints: dict[str, tuple[str, ...]] = {}
        onchanges: dict[str, list[str]] = defaultdict(list)
        seen: set[str] = set()
        for klass in cls.__mro__:
            for attr, value in klass.__dict__.items():
                if attr in seen or not callable(value):
                    continue
                checked = getattr(value, "_constrains", None)
                changed = getattr(value, "_onchange", None)
                if checked is None and changed is None:
                    continue
                seen.add(attr)
                if checked is not None:
                    for name in checked:
                        if name not in cls._fields:
                            raise TypeError(
                                f"{cls._name}.{attr}: @constrains on unknown field {name!r}"
                            )
                    constraints[attr] = checked
                if changed is not None:
                    for name in changed:
                        if name not in cls._fields:
                            raise TypeError(
                                f"{cls._name}.{attr}: @onchange on unknown field {name!r}"
                            )
                        onchanges[name].append(attr)
        same_company = [n for n, x in cls._fields.items() if getattr(x, "same_company", False)]
        if same_company:
            for name in same_company:
                comodel = self.models.get(cls._fields[name].comodel_name)
                if comodel is None or "company_id" not in comodel._fields:
                    raise TypeError(f"{cls._fields[name]}: same_company=True needs a company_id "
                                    "field on the comodel")  # fmt: skip
                if not cls._fields[name].per_company and "company_id" not in cls._fields:
                    raise TypeError(f"{cls._fields[name]}: same_company=True needs a company_id "
                                    f"field on {cls._name}")  # fmt: skip
            constraints["_check_same_company"] = (*same_company, "company_id")
        self.constraint_methods[cls._name] = list(constraints.items())
        self.onchange_methods[cls._name] = dict(onchanges)

    @staticmethod
    def _wrap_create(model_class: type[BaseModel]) -> None:
        def create(self: BaseModel, vals_list: Any) -> BaseModel:
            if isinstance(vals_list, Mapping):
                vals_list = [vals_list]
            return super(model_class, self).create(list(vals_list))  # type: ignore[misc]

        create.__doc__ = BaseModel.create.__doc__
        create.__qualname__ = f"{model_class._name}.create"
        model_class.create = create  # type: ignore[method-assign]

    def _setup_relations(self) -> None:
        inverse_one2many: dict[f.Field[Any], list[f.Field[Any]]] = defaultdict(list)
        referencing: dict[str, list[f.Field[Any]]] = defaultdict(list)
        relations: dict[str, list[f.Field[Any]]] = defaultdict(list)
        for cls in self.models.values():
            for field in cls._fields.values():
                if not field.relational or not field.store or field.related or cls._virtual:
                    continue
                referencing[field.comodel_name].append(field)
                if field.type == "one2many":
                    inverse = self.models[field.comodel_name]._fields[field.inverse_name]  # type: ignore[attr-defined,index]
                    inverse_one2many[inverse].append(field)
                elif field.type == "many2many" and not cls._abstract:
                    relations[field.relation].append(field)
        for relation, rel_fields in relations.items():
            first = rel_fields[0]
            model_table = self.models[first.model_name]._table
            comodel_table = self.models[first.comodel_name]._table
            for other in rel_fields[1:]:
                same = (other.model_name, other.comodel_name, other.column1, other.column2) == (
                    first.model_name,
                    first.comodel_name,
                    first.column1,
                    first.column2,
                )
                mirror = (other.model_name, other.comodel_name, other.column1, other.column2) == (
                    first.comodel_name,
                    first.model_name,
                    first.column2,
                    first.column1,
                )
                if not (same or mirror):
                    raise TypeError(
                        f"{other}: relation table {relation!r} is already used by {first}"
                    )
            col1, col2 = first.column1, first.column2
            table = sa.Table(
                relation,
                self.metadata,
                sa.Column(col1, sa.Integer, sa.ForeignKey(f"{model_table}.id", ondelete="CASCADE",
                          name=ident(f"{relation}_{col1}_fkey")), primary_key=True),
                sa.Column(col2, sa.Integer, sa.ForeignKey(f"{comodel_table}.id", ondelete="CASCADE",
                          name=ident(f"{relation}_{col2}_fkey")), primary_key=True),
            )  # fmt: skip
            sa.Index(ident(f"{relation}__{col2}_index"), table.c[col2])
            self.relation_tables[relation] = table
            many2many_inverses: dict[f.Field[Any], list[f.Field[Any]]] = self.many2many_inverses
            for field in rel_fields:
                many2many_inverses[field] = [
                    other for other in rel_fields
                    if other is not field and other.model_name == field.comodel_name
                    and other.column1 == field.column2
                ]  # fmt: skip
        self.inverse_one2many = dict(inverse_one2many)
        self.fields_referencing = dict(referencing)

    def _resolve_path(
        self, cls: type[BaseModel], path: str, owner: f.Field[Any]
    ) -> list[f.Field[Any]]:
        chain: list[f.Field[Any]] = []
        current = cls
        for index, part in enumerate(path.split(".")):
            field = current._fields.get(part)
            if field is None:
                raise TypeError(
                    f"{owner}: dependency {path!r} has no field {part!r} on {current._name}"
                )
            chain.append(field)
            if index < len(path.split(".")) - 1:
                if not field.relational:
                    raise TypeError(f"{owner}: dependency {path!r}: {field} is not relational")
                current = self.models[field.comodel_name]
        return chain

    def _setup_triggers(self) -> None:
        triggers: dict[f.Field[Any], list[tuple[f.Field[Any], tuple[f.Field[Any], ...]]]] = (
            defaultdict(list)
        )
        computed: dict[tuple[str, str], list[f.Field[Any]]] = defaultdict(list)
        for cls in self.models.values():
            for field in cls._fields.values():
                if not field.compute:
                    continue
                if isinstance(field.compute, str):
                    computed[(cls._name, field.compute)].append(field)
                if cls._abstract:  # it has no records: those of its users are computed
                    continue
                for path in field.depends:
                    chain = self._resolve_path(cls, path, field)
                    for index, dependency in enumerate(chain):
                        if dependency.name == "id":
                            continue
                        entry = (field, tuple(chain[:index]))
                        if entry not in triggers[dependency]:
                            triggers[dependency].append(entry)
        self.field_triggers = dict(triggers)
        for group in computed.values():
            stored = {field.store for field in group}
            if len(stored) > 1:
                raise TypeError(f"fields {group} share a compute method but not the same store=")
            for field in group:
                self.field_computed[field] = group

    def match_unique_message(self, error: str) -> Any:
        """The message of the unique index a SQLite error message refers to, if any."""
        match = _SQLITE_UNIQUE.search(error)
        if not match:
            return None
        if index := _SQLITE_INDEX.match(match.group(1)):  # an index on an expression
            return self.constraint_messages.get(index.group(1))
        parts = [part.strip() for part in match.group(1).split(",")]
        table = parts[0].split(".", 1)[0]
        columns = tuple(part.split(".", 1)[-1] for part in parts)
        for index_table, index_columns, message in self.unique_indexes:
            if index_table == table and set(index_columns) == set(columns):
                return message
        return None


def module_of(definition: type) -> str | None:
    """The addon a definition belongs to: ``modora.addons.<name>.…`` → ``name``."""
    parts = definition.__module__.split(".")
    if len(parts) >= 3 and parts[0] == "modora" and parts[1] == "addons":
        return parts[2]
    return None
