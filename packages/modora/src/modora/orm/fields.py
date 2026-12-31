# SPDX-License-Identifier: Apache-2.0
"""Field descriptors.

A field declared in a model *definition* is a template. When a registry composes the concrete
model class, it merges the templates of every definition (so a module can redefine
``name = fields.Char(required=False)``) into one fresh field per concrete class.

Values flow through four formats:

* **write** value: what callers pass to ``create``/``write`` (``3``, ``"draft"``, a record),
* **cache** value: what the transaction cache stores (ids for relations, ``date`` objects),
* **record** value: what attribute access returns (recordsets for relations),
* **column** value: what is sent to and read from the database.
"""

from __future__ import annotations

import base64
import functools
from collections.abc import Callable, Iterable, Iterator, Sequence
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any, ClassVar, Self, overload

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from modora.exceptions import ValidationError
from modora.orm.commands import normalize_commands
from modora.tools import json
from modora.tools.i18n import SOURCE_LANG, _

if TYPE_CHECKING:
    from modora.orm.models import BaseModel
    from modora.orm.registry import Registry

__all__ = [
    "Binary",
    "Boolean",
    "Char",
    "Date",
    "Datetime",
    "Field",
    "Float",
    "Html",
    "Id",
    "Integer",
    "Json",
    "Many2many",
    "Many2one",
    "Monetary",
    "One2many",
    "Selection",
    "Text",
]

PREFETCH_MAX = 10_000  # records fetched together per query

_BASE_ATTRS: dict[str, Any] = {
    "string": None,
    "help": None,
    "required": False,
    "readonly": None,  # resolved in setup
    "index": False,
    "default": None,
    "copy": None,  # resolved in setup
    "groups": None,
    "private": False,
    "ai": True,
    "compute": None,
    "store": None,  # resolved in setup
    "inverse": None,
    "search": None,
    "related": None,
    "depends": None,
    "precompute": False,
    "translate": False,
    "per_company": False,
    "prefetch": None,  # resolved in setup
    "tracking": False,
    "config_param": None,
    "implies_group": None,
    "installs_module": None,
    "custom": False,
    "formula": None,
    "live": False,
    "widget": None,
}

UNTRACKABLE = frozenset({"one2many", "many2many", "binary", "json"})
"""Field types whose changes cannot be tracked (``tracking=True``)."""


SETTING_OPTIONS = ("config_param", "implies_group", "installs_module")
"""Field options of ``sys.settings`` fields: what saving the settings sets."""

SETTING_TYPES = frozenset(
    {"char", "text", "selection", "integer", "float", "boolean", "date", "datetime", "many2one"}
)
"""Field types that can hold a ``sys.config`` parameter (``config_param=``)."""


PER_COMPANY_TYPES = frozenset(
    {"char", "text", "html", "selection", "integer", "float", "monetary", "boolean", "date",
     "datetime", "many2one"}
)  # fmt: skip
"""Field types that can hold one value per company (``per_company=True``)."""


def company_key(env: Any) -> str:
    """The key of the current company in the values of ``per_company`` fields."""
    ids = env.context.get("allowed_company_ids")
    if ids:
        return str(ids[0])
    return str(env.company.id or 0)


def TRANSLATED_TYPE() -> sa.types.TypeEngine[Any]:
    """Column type of translated fields: JSON (``jsonb`` on PostgreSQL)."""
    return sa.JSON().with_variant(JSONB(), "postgresql")


class Field[T]:
    """Base class of all fields. See the module docstring for the value formats."""

    type: ClassVar[str] = "field"
    relational: ClassVar[bool] = False
    has_column: ClassVar[bool] = True  # whether a stored field of this type has its own column
    _extra_attrs: ClassVar[dict[str, Any]] = {}

    # attributes resolved by setup (declared for type checkers)
    name: str
    model_name: str
    string: str
    help: str | None
    required: bool
    readonly: bool
    index: bool
    default: Any
    copy: bool
    groups: str | None
    private: bool
    """Only code running as superuser reads, writes or searches the field; it is left out of
    default reads and field descriptions (used for secrets such as password hashes)."""
    ai: bool
    """``False``: the assistant never reads, searches, groups or describes the field, so its
    values are never sent to a model provider (salaries, health data …)."""
    compute: str | Callable[[Any], None] | None
    store: bool
    inverse: str | Callable[[Any], None] | None
    search: str | Callable[..., Any] | None
    related: str | None
    depends: tuple[str, ...]
    precompute: bool
    translate: bool
    per_company: bool
    """The field holds one value per company (JSON keyed by company id): records read and
    write the value of their environment's current company."""
    prefetch: bool
    tracking: bool
    """Changes made by ``write`` are logged on the record's thread (models inheriting
    ``mail.thread``, :meth:`BaseModel._track_changes`)."""
    config_param: str | None
    """(``sys.settings`` fields) the ``sys.config`` parameter the field reads and sets."""
    implies_group: str | None
    """(``sys.settings`` Boolean fields) the external id of a group that internal users get
    (``base.group_user`` implies it) while the field is set."""
    installs_module: str | None
    """(``sys.settings`` Boolean fields) the module that saving the field set installs."""
    custom: bool
    """A custom field: made in the client, by a row of ``sys.custom_field``
    (:mod:`modora.orm.custom_fields`)."""
    keyed: bool = False
    """The value is a key of the model's ``custom`` JSON column: read, searched, sorted and
    grouped like a stored field, though it has no column. True of most custom fields."""
    formula: Any
    """(custom fields) the :class:`~modora.orm.formulas.Formula` that computes the field."""
    live: bool
    """(custom fields with a formula) the result is computed when read, never stored."""
    widget: str | None
    """The widget of the views that name none (``email``, ``image``)."""
    column: bool
    value_to_column: Callable[[Any], Any]
    """(``per_company`` fields) one company's cache value → its JSON value."""
    value_from_column: Callable[[Any], Any]
    """(``per_company`` fields) one company's JSON value → its cache value."""
    # relational attributes (set by the relational subclasses; declared here for typing)
    comodel_name: Any = None
    inverse_name: Any = None
    relation: Any = None
    column1: Any = None
    column2: Any = None
    ondelete: Any = None
    domain: Any = None
    related_field: Any = None
    module: str | None = None  # the module that added the field to its model (set by the registry)

    def __init__(self, string: str | None = None, **kwargs: Any) -> None:
        if string is not None:
            kwargs["string"] = string
        unknown = set(kwargs) - set(_BASE_ATTRS) - set(self._extra_attrs)
        if unknown:
            raise TypeError(f"{type(self).__name__}: unknown parameter(s) {sorted(unknown)}")
        self._args: dict[str, Any] = kwargs
        self.name = ""
        self.model_name = ""
        self._setup_done = False

    def __set_name__(self, owner: type, name: str) -> None:
        self.name = name

    def __repr__(self) -> str:
        if self.model_name:
            return f"{self.model_name}.{self.name}"
        return f"<{type(self).__name__} {self.name or '?'}>"

    # ------------------------------------------------------------ setup
    @classmethod
    def merge(cls, templates: Sequence[Field[Any]]) -> Field[Any]:
        """A fresh field combining the arguments of ``templates`` (later ones win)."""
        args: dict[str, Any] = {}
        field_cls: type[Field[Any]] = type(templates[0])
        for template in templates:
            if type(template) is not field_cls:  # redefined with another type: start over
                field_cls, args = type(template), {}
            args = field_cls._merge_args(args, template._args)
        field = field_cls.__new__(field_cls)
        field._args = args
        field.name = ""
        field.model_name = ""
        field._setup_done = False
        return field

    @classmethod
    def _merge_args(cls, base: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
        return {**base, **new}

    def setup_base(self, model_cls: type[BaseModel], name: str) -> None:
        """First setup pass: resolve attributes that need only the field's own model."""
        attrs = {**_BASE_ATTRS, **self._extra_attrs, **self._args}
        for key, value in attrs.items():
            setattr(self, key, value)
        self.name = name
        self.model_name = model_cls._name
        computed = bool(self.compute or self.related)
        if self.store is None:
            self.store = not computed
        if self.readonly is None:
            self.readonly = computed and not self.inverse
        if self.copy is None:
            self.copy = not computed and self._default_copy()
        if self.prefetch is None:  # secrets are read only when asked for, never with their row
            self.prefetch = self._default_prefetch() and not self.private
        self.depends = tuple(self.depends or ())
        if not self.string:
            label = name.removesuffix("_ids").removesuffix("_id") if self.relational else name
            self.string = label.replace("_", " ").strip().capitalize() or name
        self.column = bool(self.store and self.has_column)
        if self.translate and not isinstance(self, _String):
            raise TypeError(f"{self}: only Char, Text and Html fields can be translated")
        if self.per_company:
            self._setup_per_company()
        if self.precompute and not (self.compute and self.store):
            raise TypeError(f"{self}: precompute=True needs a stored computed field")
        if self.tracking and (self.type in UNTRACKABLE or not self.store):
            raise TypeError(f"{self}: tracking=True needs a stored scalar or many2one field")
        if self.custom:
            self._setup_custom(model_cls)
        options = [key for key in SETTING_OPTIONS if getattr(self, key)]
        if options:
            if len(options) > 1:
                raise TypeError(f"{self}: use only one of {', '.join(options)}")
            if options[0] != "config_param" and self.type != "boolean":
                raise TypeError(f"{self}: {options[0]}= needs a Boolean field")
            if options[0] == "config_param" and self.type not in SETTING_TYPES:
                raise TypeError(f"{self}: config_param= needs a scalar or many2one field")

    def _setup_per_company(self) -> None:
        """Wrap the value conversions of this field so its cache holds
        ``{company id: value}`` and records see the value of their current company."""
        if self.type not in PER_COMPANY_TYPES:
            raise TypeError(f"{self}: per_company=True needs a scalar or many2one field")
        if self.compute or self.related or not self.store or self.required or self.translate:
            raise TypeError(f"{self}: per_company fields are stored, not computed, not required "
                            "and not translated")  # fmt: skip
        if self.index or self.tracking:
            raise TypeError(f"{self}: per_company fields cannot be indexed or tracked")
        cls = type(self)
        base_cache = cls.convert_to_cache.__get__(self)
        base_to_column = cls.convert_to_column.__get__(self)
        base_from_column = cls.convert_from_column.__get__(self)
        base_record = cls.convert_to_record.__get__(self)
        many2one = self.type == "many2one"

        def to_json(value: Any) -> Any:
            value = base_to_column(value)
            return value.isoformat() if isinstance(value, date) else value

        def convert_to_cache(value: Any, record: BaseModel, validate: bool = True) -> Any:
            if isinstance(value, dict):
                values = {
                    str(key): base_cache(item, record, validate) for key, item in value.items()
                }
                return {key: item for key, item in values.items() if item is not None} or None
            cached = base_cache(value, record, validate)
            return None if cached is None else {company_key(record.env): cached}

        def convert_to_record(value: Any, record: BaseModel) -> Any:
            item = value.get(company_key(record.env)) if isinstance(value, dict) else None
            if many2one:  # no prefetch over the other records' values (they are dicts)
                comodel = record.env[self.comodel_name]
                return comodel._browse(record.env, (item,) if item else (), (item,) if item else ())
            return base_record(item, record)

        def convert_to_column(value: Any) -> Any:
            if not isinstance(value, dict):
                return None
            return {key: to_json(item) for key, item in value.items()} or None

        def convert_from_column(value: Any) -> Any:
            if isinstance(value, str):  # SQLite may hand back the JSON text
                value = json.loads(value)
            if not isinstance(value, dict):
                return None
            values = {str(key): base_from_column(item) for key, item in value.items()}
            return {key: item for key, item in values.items() if item is not None} or None

        self.convert_to_cache = convert_to_cache  # type: ignore[method-assign]
        self.convert_to_record = convert_to_record  # type: ignore[method-assign]
        self.convert_to_column = convert_to_column  # type: ignore[method-assign]
        self.convert_from_column = convert_from_column  # type: ignore[method-assign]
        self.value_to_column = to_json
        self.value_from_column = base_from_column

    def _setup_custom(self, model_cls: type[BaseModel]) -> None:
        """A custom field: a formula, a file, a list, or a value kept in the ``custom`` JSON
        column, with the JSON conversions of its values (``value_to_column`` and
        ``value_from_column``)."""
        from modora.orm import custom_fields

        if self.type not in custom_fields.TYPES or self.per_company or self.translate:
            raise TypeError(f"{self}: a {self.type} field cannot be a custom field")
        if not getattr(model_cls, "_custom_fields", False):
            raise TypeError(f"{self}: {model_cls._name} has no custom fields (_custom_fields)")
        self.column = False
        self.value_to_column = functools.partial(custom_fields.to_json, self)
        self.value_from_column = functools.partial(custom_fields.from_json, self)
        if self.formula is not None:
            self.store = self.keyed = not self.live
            self.compute = functools.partial(custom_fields.calculate, field=self)
            self.depends = (*self.formula.depends, *(() if self.live else ("custom",)))
            self.readonly, self.copy, self.prefetch = True, False, False
        elif self.related or self.type in ("one2many", "binary"):
            self.copy = self.type == "binary" and not self.related
        else:
            self.keyed = True
            self.store = False
            self.compute = "_compute_custom_fields"
            self.inverse = "_inverse_custom_fields"
            self.depends = ("custom",)
            self.readonly = bool(self._args.get("readonly"))
            self.copy = self._args.get("copy") is not False
            self.prefetch = False

    def merge_company(self, current: Any, value: Any, record: BaseModel) -> Any:
        """The cache value of a ``per_company`` field after writing ``value`` for the current
        company over ``current`` (an empty value removes that company's value)."""
        cached = type(self).convert_to_cache(self, value, record)
        values: dict[str, Any] = dict(current) if isinstance(current, dict) else {}
        key = company_key(record.env)
        if cached is None:
            values.pop(key, None)
        else:
            values[key] = cached
        return values or None

    def setup_full(self, model_cls: type[BaseModel], registry: Registry) -> None:
        """Second setup pass: resolve related fields and compute dependencies."""
        if self.related:
            self._setup_related(model_cls, registry)
        if self.compute and not self.depends:
            method = (
                getattr(model_cls, self.compute, None)
                if isinstance(self.compute, str)
                else self.compute
            )
            if isinstance(self.compute, str) and method is None:
                raise TypeError(f"{self}: compute method {self.compute!r} not found")
            declared = getattr(method, "_depends", ())
            if len(declared) == 1 and callable(declared[0]):
                declared = tuple(declared[0](model_cls))
            self.depends = tuple(declared)
        self._setup_done = True

    def _default_copy(self) -> bool:
        return True

    def _default_prefetch(self) -> bool:
        return True

    def _setup_related(self, model_cls: type[BaseModel], registry: Registry) -> None:
        path = str(self.related).split(".")
        current = model_cls
        target: Field[Any] | None = None
        for index, part in enumerate(path):
            target = current._fields.get(part)
            if target is None:
                raise TypeError(f"{self}: related path {self.related!r} has no field {part!r}")
            if index < len(path) - 1:
                if not target.relational:
                    raise TypeError(f"{self}: {part!r} in {self.related!r} is not relational")
                current = registry[target.comodel_name]
        assert target is not None
        if type(target) is not type(self):
            raise TypeError(
                f"{self}: related field {target} is a {target.type}, expected {self.type}"
            )
        if not target._setup_done and target.related:
            target.setup_full(current, registry)
        self.follow(target)

    def follow(self, target: Field[Any]) -> None:
        """Become the value of ``target``, the field at the end of the path ``related``."""
        self.related_field = target
        for key in self._related_attrs():
            if key not in self._args:
                setattr(self, key, getattr(target, key))
        if "string" not in self._args:
            self.string = target.string
        self.compute = Field._compute_related
        self.depends = (self.related,)  # type: ignore[assignment]
        if self.search is None:
            self.search = Field._search_related
        if "readonly" not in self._args:
            self.readonly = True  # writable only when declared with readonly=False
        if not self.readonly and self.inverse is None:
            self.inverse = Field._inverse_related

    def _related_attrs(self) -> tuple[str, ...]:
        return ("help", "groups")

    # related implementation (called with the field as first argument through partial binding)
    @staticmethod
    def _compute_related(records: BaseModel, field: Field[Any] | None = None) -> None:
        assert field is not None
        path = str(field.related).split(".")
        for record in records:
            value: Any = record
            for part in path[:-1]:
                value = value[part][:1]
            record[field.name] = (
                value[path[-1]] if value else field.convert_to_record(field.null(), record)
            )

    @staticmethod
    def _inverse_related(records: BaseModel, field: Field[Any] | None = None) -> None:
        assert field is not None
        path = str(field.related).split(".")
        for record in records:
            target: Any = record
            for part in path[:-1]:
                target = target[part][:1]
            if target:
                target[path[-1]] = record[field.name]

    @staticmethod
    def _search_related(
        model: BaseModel, operator: str, value: Any, field: Field[Any] | None = None
    ) -> list[Any]:
        assert field is not None
        return [(field.related, operator, value)]

    # ------------------------------------------------------------ SQL
    def sa_type(self) -> sa.types.TypeEngine[Any]:
        raise NotImplementedError

    def sa_column(self) -> sa.Column[Any]:
        return sa.Column(
            self.name,
            TRANSLATED_TYPE() if self.translate or self.per_company else self.sa_type(),
            nullable=not (self.required and not self.compute),
            index=False,  # indexes are declared explicitly with stable names
            info={"per_company": True} if self.per_company else {},
        )

    # ------------------------------------------------------------ value conversion
    @property
    def saved(self) -> bool:
        """Whether the value is in the database: in a column, a table of links or, for custom
        fields, the ``custom`` column."""
        return bool(self.store or self.keyed)

    @property
    def entered(self) -> bool:
        """Whether the value is saved as people enter it, not computed from others."""
        if self.keyed:
            return self.formula is None
        return bool(self.store and not self.compute and not self.related)

    def null(self) -> Any:
        """The cache value meaning "no value"."""
        return None

    def convert_to_cache(self, value: Any, record: BaseModel, validate: bool = True) -> Any:
        return None if value is False else value

    def convert_to_record(self, value: Any, record: BaseModel) -> Any:
        return value

    def convert_to_column(self, value: Any) -> Any:
        return value

    def convert_from_column(self, value: Any) -> Any:
        return value

    def convert_to_read(self, value: Any, record: BaseModel) -> Any:
        """Record value → plain Python value for ``read()`` (JSON-friendly through orjson)."""
        return value

    def convert_to_write(self, value: Any, record: BaseModel) -> Any:
        """Record value → value accepted by ``write()``."""
        return value

    def get_default(self, model: BaseModel) -> Any:
        """The field's default for new records, as a write value (``None`` if no default)."""
        default = self.default
        if callable(default):
            return default(model)
        return default

    def implicit_default(self) -> Any:
        """Value stored when no default and no value are given (``None`` → NULL)."""
        return None

    # ------------------------------------------------------------ descriptor
    @overload
    def __get__(self, record: None, owner: Any = None) -> Self: ...

    @overload
    def __get__(self, record: BaseModel, owner: Any = None) -> T: ...

    def __get__(self, record: BaseModel | None, owner: Any = None) -> Any:
        if record is None:
            return self
        ids = record._ids
        if len(ids) != 1:
            if not ids:
                return self.convert_to_record(self.null(), record)
            raise ValueError(f"expected a single record, got {record!r} (reading {self.name})")
        id_ = ids[0]
        env = record.env
        if not env.su and type(id_) is int:
            record._check_readable(id_)
        field_cache = env.transaction.cache[self]
        try:
            value = field_cache[id_]
        except KeyError:
            value = self._cache_miss(record, id_)
        return self.convert_to_record(value, record)

    def values_of(self, records: BaseModel) -> list[Any]:
        """The value of every record, as reading them one by one gives them. For the fields
        of this module that hold no records it is one pass over the cache, without a recordset
        for each record: a sum over the thousand lines of an order."""
        if (
            self.relational
            or type(self).__get__ is not Field.__get__
            or getattr(self.convert_to_record, "__module__", None) != __name__
        ):
            return [self.__get__(record) for record in records]
        env = records.env
        transaction, convert = env.transaction, self.convert_to_record
        checked: Any = None if env.su else records._verified_ids()
        cache = transaction.cache[self]
        values = []
        for id_ in records._ids:
            if checked is not None and type(id_) is int and id_ not in checked:
                records._check_readable(id_)
            try:
                value = cache[id_]
            except KeyError:
                record = records.browse(id_).with_prefetch(records._prefetch_ids)
                value = self._cache_miss(record, id_)
                cache = transaction.cache[self]
            values.append(convert(value, records))
        return values

    def _cache_miss(self, record: BaseModel, id_: Any) -> Any:
        transaction = record.env.transaction
        real = type(id_) is int
        if self.compute:
            if self.store and real:
                if id_ in transaction.tocompute.get(self, ()):
                    # asked for while others are computed (the name of a parent, for its
                    # child): this one alone, as those may be waiting for it
                    record._recompute_field(
                        self, (id_,) if transaction.protected.get(self) else None
                    )
                else:
                    record._fetch_field(self)
            else:
                if id_ in transaction.protected.get(self, ()):
                    return self.null()
                if not real and not self.depends and getattr(id_, "origin", None):
                    # nothing in the form changes it (a count of related records): a draft of
                    # an existing record has what that record has
                    transaction.cache[self][id_] = self._new_record_value(record, id_)
                    return transaction.cache[self][id_]
                self.compute_value(record._missing_in_prefetch(self))
        elif not real:
            transaction.cache[self][id_] = self._new_record_value(record, id_)
        else:
            record._fetch_field(self)
        try:
            return transaction.cache[self][id_]
        except KeyError:
            if self.compute and not (self.store and real):
                raise ValueError(f"compute method of {self} did not assign {record!r}") from None
            record._raise_unreadable(self)
            raise

    def _new_record_value(self, record: BaseModel, id_: Any) -> Any:
        origin = getattr(id_, "origin", None)
        if origin and (self.store or not self.depends):
            origin_record = record.browse(origin)
            return self.convert_to_cache(self.__get__(origin_record), record, validate=False)
        return self.null()

    def __set__(self, records: BaseModel, value: Any) -> None:
        transaction = records.env.transaction
        ids = records._ids
        protected = transaction.protected.get(self)
        if protected and all(id_ in protected for id_ in ids):
            # assignment from a compute method: cache it, write it at flush
            cache_value = self.convert_to_cache(value, records, validate=False)
            unknown = False
            if self.type == "monetary" and cache_value and records._name in records.pool.amounts:
                # rounded now: the method may read it back
                currency = records.pool.amount_currency.get(self)
                rounded = (
                    transaction.rounded(currency, ids[0], cache_value)
                    if currency is not None and len(ids) == 1 else None
                )  # fmt: skip
                unknown = rounded is None
                cache_value = cache_value if rounded is None else rounded
            field_cache = transaction.cache[self]
            for id_ in ids:
                field_cache[id_] = cache_value
            if self.column or (self.keyed and self.store):
                transaction.dirty[self].update(id_ for id_ in ids if type(id_) is int)
            if unknown:
                records._round_amounts((self.name,))
            return
        new = [id_ for id_ in ids if type(id_) is not int]
        if new:
            records.browse(new)._update_new_records({self.name: value})
        real = [id_ for id_ in ids if type(id_) is int]
        if real:
            if self.type == "many2one" and hasattr(value, "_ids") and len(value) < 2:
                value = value.id  # what clients send, for the ``write`` methods of models
            records.browse(real).write({self.name: value})

    # ------------------------------------------------------------ computation
    def compute_value(self, records: BaseModel) -> None:
        """Run the compute method on ``records`` and cache the results."""
        transaction = records.env.transaction
        fields = records.pool.field_computed.get(self, [self])
        ids = set(records._ids)
        # those a computation further out has protected already stay so until it ends
        fresh = {field: ids - transaction.protected[field] for field in fields}
        for field in fields:
            transaction.protected[field].update(ids)
        try:
            if isinstance(self.compute, str):
                getattr(records, self.compute)()
            elif self.compute is Field._compute_related:
                Field._compute_related(records, self)
            else:
                self.compute(records)  # type: ignore[misc]
        finally:
            for field in fields:
                transaction.protected[field].difference_update(fresh[field])
        for field in fields:
            if field.store:
                pending = transaction.tocompute.get(field)
                if pending:
                    pending.difference_update(ids)
                missing = [i for i in records._ids if i not in transaction.cache[field]]
                if missing:
                    raise ValueError(f"compute method of {field} did not assign {missing[:5]}")

    def determine_inverse(self, records: BaseModel) -> None:
        if isinstance(self.inverse, str):
            getattr(records, self.inverse)()
        elif self.inverse is Field._inverse_related:
            Field._inverse_related(records, self)
        elif self.inverse is not None:
            self.inverse(records)

    def determine_domain(self, model: BaseModel, operator: str, value: Any) -> list[Any]:
        if isinstance(self.search, str):
            return getattr(model, self.search)(operator, value)
        if self.search is Field._search_related:
            return Field._search_related(model, operator, value, self)
        if self.search is None:
            raise ValueError(f"field {self} is not stored and has no search method")
        return self.search(model, operator, value)


# ================================================================ scalar fields


class Id(Field[int]):
    """The ``id`` field (primary key)."""

    type = "integer"
    has_column = False  # the primary key column is created by the table builder

    def setup_base(self, model_cls: type[BaseModel], name: str) -> None:
        super().setup_base(model_cls, name)
        self.readonly = True
        self.copy = False
        self.store = True
        self.column = False
        self.prefetch = False
        self.string = "ID"

    def __get__(self, record: BaseModel | None, owner: Any = None) -> Any:
        if record is None:
            return self
        ids = record._ids
        if not ids:
            return None
        if len(ids) != 1:
            raise ValueError(f"expected a single record, got {record!r} (reading id)")
        return ids[0]

    def __set__(self, records: BaseModel, value: Any) -> None:
        raise TypeError("the id field is read-only")


class Boolean(Field[bool]):
    type = "boolean"

    def sa_type(self) -> sa.types.TypeEngine[Any]:
        return sa.Boolean()

    def convert_to_cache(self, value: Any, record: BaseModel, validate: bool = True) -> Any:
        return bool(value)

    def convert_to_record(self, value: Any, record: BaseModel) -> Any:
        return bool(value)

    def convert_from_column(self, value: Any) -> Any:
        return bool(value)

    def implicit_default(self) -> Any:
        return False


class Integer(Field[int]):
    type = "integer"

    def sa_type(self) -> sa.types.TypeEngine[Any]:
        return sa.Integer()

    def convert_to_cache(self, value: Any, record: BaseModel, validate: bool = True) -> Any:
        if value is None or value is False:
            return None
        if isinstance(value, str):
            value = value.strip() or 0
        return int(value)

    def convert_to_record(self, value: Any, record: BaseModel) -> Any:
        return value or 0

    def implicit_default(self) -> Any:
        return 0


class Float(Field[float]):
    """Floating point number. With ``digits=(precision, scale)`` it is stored as ``numeric``
    and rounded to ``scale`` decimals."""

    type = "float"
    _extra_attrs: ClassVar[dict[str, Any]] = {"digits": None}
    digits: tuple[int, int] | None

    def sa_type(self) -> sa.types.TypeEngine[Any]:
        if self.digits:
            precision, scale = self.digits
            return sa.Numeric(precision, scale, asdecimal=False)
        return sa.Float(53)

    def convert_to_cache(self, value: Any, record: BaseModel, validate: bool = True) -> Any:
        if value is None or value is False:
            return None
        if isinstance(value, str):
            value = value.strip() or 0.0
        value = float(value)
        if self.digits:
            value = round(value, self.digits[1])
        return value

    def convert_from_column(self, value: Any) -> Any:
        return None if value is None else float(value)

    def convert_to_record(self, value: Any, record: BaseModel) -> Any:
        return value or 0.0

    def implicit_default(self) -> Any:
        return 0.0


class Monetary(Float):
    """An amount in the currency given by ``currency_field`` (default: ``currency_id``), stored
    as ``numeric``.

    Amounts are rounded to the currency when they are written, computed or put on a draft, and
    again when the record's currency changes; without a currency they stay as given. With
    ``digits=`` the field has that precision instead, whatever the currency (unit prices)."""

    type = "monetary"
    _extra_attrs: ClassVar[dict[str, Any]] = {"digits": None, "currency_field": None}
    currency_field: str | None

    def sa_type(self) -> sa.types.TypeEngine[Any]:
        if self.digits:
            return super().sa_type()
        return sa.Numeric(asdecimal=False)


class _String(Field[str]):
    """Text fields. With ``translate=True`` the column holds one text per language,
    ``{"en_US": "Order", "fr_FR": "Commande"}`` (JSON): records read the text of their
    environment's language (else the ``en_US`` source), and writes change that language only
    (the source too when it has none yet)."""

    def _clean(self, value: Any, validate: bool) -> str | None:
        return value if isinstance(value, str) else str(value)

    def convert_to_cache(self, value: Any, record: BaseModel, validate: bool = True) -> Any:
        if value is None or value is False:
            return None
        if not self.translate:
            return self._clean(value, validate)
        if isinstance(value, dict):
            texts = {
                str(lang): self._clean(text, validate)
                for lang, text in value.items()
                if text is not None and text is not False
            }
            texts = {lang: text for lang, text in texts.items() if text is not None}
            return texts or None
        text = self._clean(value, validate)
        if text is None:
            return None
        lang = record.env.lang or SOURCE_LANG
        return {SOURCE_LANG: text} if lang == SOURCE_LANG else {SOURCE_LANG: text, lang: text}

    def convert_to_record(self, value: Any, record: BaseModel) -> Any:
        if not self.translate or not isinstance(value, dict):
            return value
        lang = record.env.lang or SOURCE_LANG
        if lang in value:
            return value[lang]
        return value.get(SOURCE_LANG, next(iter(value.values()), None))

    def merge_translation(self, current: Any, value: Any, lang: str | None) -> Any:
        """The cache value after writing ``value`` in language ``lang`` over ``current``."""
        if value is None or value is False:
            return None
        if isinstance(value, dict):
            return self.convert_to_cache(value, None, True)  # type: ignore[arg-type]
        text = self._clean(value, True) or ""
        lang = lang or SOURCE_LANG
        texts: dict[str, str] = dict(current) if isinstance(current, dict) else {}
        if isinstance(current, str):  # a value stored before the field was translated
            texts = {SOURCE_LANG: current}
        texts[lang] = text
        texts.setdefault(SOURCE_LANG, text)
        return texts


class Char(_String):
    """Single-line text, ``varchar`` (optionally limited to ``size`` characters)."""

    type = "char"
    _extra_attrs: ClassVar[dict[str, Any]] = {"size": None, "trim": True}
    size: int | None
    trim: bool

    def sa_type(self) -> sa.types.TypeEngine[Any]:
        return sa.String(self.size) if self.size else sa.String()

    def _clean(self, value: Any, validate: bool) -> str | None:
        value = value if isinstance(value, str) else str(value)
        if self.trim:
            value = value.strip()
        if validate and self.size and len(value) > self.size:
            raise ValidationError(
                _("{value}: at most {size} characters allowed", value=self.string, size=self.size)
            )
        return value

    def _related_attrs(self) -> tuple[str, ...]:
        return (*super()._related_attrs(), "size")


class Text(_String):
    """Multi-line text."""

    type = "text"

    def sa_type(self) -> sa.types.TypeEngine[Any]:
        return sa.Text()


class Html(Text):
    """HTML content (sanitising arrives with the web client)."""

    type = "html"


class Selection(Field[str]):
    """One value from a fixed list of ``(value, label)`` pairs.

    ``selection`` is the list, a method name, or a callable taking the model. A module that
    extends the model can add values with ``fields.Selection(selection_add=[...])``.
    """

    type = "selection"
    _extra_attrs: ClassVar[dict[str, Any]] = {"selection": None, "selection_add": None}
    selection: list[tuple[str, str]] | str | Callable[[Any], list[tuple[str, str]]] | None
    selection_add: list[tuple[str, str]] | None

    def __init__(self, selection: Any = None, string: str | None = None, **kwargs: Any) -> None:
        if selection is not None:
            kwargs["selection"] = selection
        super().__init__(string, **kwargs)

    @classmethod
    def _merge_args(cls, base: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
        merged = {**base, **new}
        added = new.get("selection_add")
        if added:
            current = list(base.get("selection") or [])
            if not isinstance(current, list):
                raise TypeError("selection_add needs a static selection list to extend")
            keys = {key for key, _label in added}
            merged["selection"] = [item for item in current if item[0] not in keys] + list(added)
            merged.pop("selection_add", None)
        return merged

    def sa_type(self) -> sa.types.TypeEngine[Any]:
        return sa.String()

    def get_values(self, model: BaseModel) -> list[tuple[str, str]]:
        selection = self.selection
        if isinstance(selection, str):
            return list(getattr(model, selection)())
        if callable(selection):
            return list(selection(model))
        return list(selection or [])

    def convert_to_cache(self, value: Any, record: BaseModel, validate: bool = True) -> Any:
        if value is None or value is False:
            return None
        if validate and value not in {key for key, _label in self.get_values(record)}:
            raise ValidationError(
                _("{value}: invalid value {value2!r}", value=self.string, value2=value)
            )
        return value

    def _related_attrs(self) -> tuple[str, ...]:
        return (*super()._related_attrs(), "selection")


def _to_datetime(value: Any) -> datetime | None:
    if type(value) is datetime and value.tzinfo is None:  # nearly always, from the database
        return value
    if value is None or value is False or value == "":
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(UTC).replace(tzinfo=None)
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    raise ValueError(f"not a datetime: {value!r}")


def _to_date(value: Any) -> date | None:
    if value is None or value is False or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        return date.fromisoformat(value[:10])
    raise ValueError(f"not a date: {value!r}")


class Date(Field[date]):
    type = "date"

    @staticmethod
    def today(*args: Any) -> date:
        """Today's date (usable as ``default=fields.Date.today``): ``today(records)`` or
        ``today(env)`` is the day in the time zone of its user, ``today()`` the day in UTC."""
        env = getattr(args[0], "env", args[0]) if args else None
        return datetime.now(UTC if env is None else env.zone).date()

    def sa_type(self) -> sa.types.TypeEngine[Any]:
        return sa.Date()

    def convert_to_cache(self, value: Any, record: BaseModel, validate: bool = True) -> Any:
        return _to_date(value)

    def convert_from_column(self, value: Any) -> Any:
        return _to_date(value)


class Datetime(Field[datetime]):
    """A point in time, stored as naive UTC."""

    type = "datetime"

    @staticmethod
    def now(*args: Any) -> datetime:
        """Current UTC time without microseconds (usable as ``default=fields.Datetime.now``)."""
        return datetime.now(UTC).replace(tzinfo=None, microsecond=0)

    @staticmethod
    def to_datetime(value: Any) -> datetime | None:
        """A naive UTC datetime from a datetime, a date or an ISO string (``None`` if empty)."""
        return _to_datetime(value)

    def sa_type(self) -> sa.types.TypeEngine[Any]:
        return sa.DateTime()

    def convert_to_cache(self, value: Any, record: BaseModel, validate: bool = True) -> Any:
        return _to_datetime(value)

    def convert_from_column(self, value: Any) -> Any:
        return _to_datetime(value)


class Json(Field[Any]):
    """Any JSON value (``jsonb`` on PostgreSQL). ``None`` is no value: ``NULL`` in the database,
    not the JSON value ``null``, so that searches for empty fields find it."""

    type = "json"

    def sa_type(self) -> sa.types.TypeEngine[Any]:
        return sa.JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")

    def convert_to_cache(self, value: Any, record: BaseModel, validate: bool = True) -> Any:
        return value


class Binary(Field[bytes]):
    """Binary content, stored in the table (``bytea``/``BLOB``).

    Values can be written as ``bytes`` or base64 ``str``; they read back as ``bytes``.
    With ``attachment=True`` the value lives in a ``sys.attachment`` record (and so in the file
    store when one is configured) instead of a column; the attachment is deleted with the
    record and copied with it.
    """

    type = "binary"
    _extra_attrs: ClassVar[dict[str, Any]] = {"attachment": False}
    attachment: bool

    def setup_base(self, model_cls: type[BaseModel], name: str) -> None:
        if self._args.get("attachment"):
            for key in ("compute", "inverse", "related", "store"):
                if self._args.get(key):
                    raise TypeError(f"{model_cls._name}.{name}: attachment=True excludes {key}=")
            self._args = {"copy": True, **self._args}
        super().setup_base(model_cls, name)
        if self.attachment:
            self.store = False
            self.column = False
            self.compute = functools.partial(Binary._compute_attachment, field=self)
            self.inverse = functools.partial(Binary._inverse_attachment, field=self)
            if "readonly" not in self._args:
                self.readonly = False

    def setup_full(self, model_cls: type[BaseModel], registry: Registry) -> None:
        if self.attachment and "sys.attachment" not in registry:
            raise TypeError(f"{self}: attachment=True needs the sys.attachment model (base)")
        super().setup_full(model_cls, registry)

    @staticmethod
    def _attachments(records: BaseModel, field: Field[Any]) -> BaseModel:
        ids = [i for i in records._ids if type(i) is int]
        return records.env(su=True)["sys.attachment"].search(
            [("res_model", "=", field.model_name), ("res_field", "=", field.name),
             ("res_id", "in", ids)]
        )  # fmt: skip

    @staticmethod
    def _compute_attachment(records: BaseModel, field: Field[Any] | None = None) -> None:
        assert field is not None
        transaction = records.env.transaction
        cache = transaction.cache[field]
        by_record = {a.res_id: a.content for a in Binary._attachments(records, field)}
        for id_ in records._ids:
            origin = getattr(id_, "origin", None) if type(id_) is not int else id_
            cache[id_] = by_record.get(origin) if origin else None

    @staticmethod
    def _inverse_attachment(records: BaseModel, field: Field[Any] | None = None) -> None:
        assert field is not None
        attachments = Binary._attachments(records, field)
        by_record = {a.res_id: a for a in attachments}
        cache = records.env.transaction.cache[field]
        to_create = []
        for id_ in records._ids:
            if type(id_) is not int:
                continue
            value = cache.get(id_)
            attachment = by_record.get(id_)
            if not value:
                if attachment:
                    attachment.unlink()
            elif attachment:  # the type is guessed again: a PNG may replace a GIF
                attachment.write({"content": value, "mimetype": False})
            else:
                to_create.append(
                    {"name": field.name, "res_model": field.model_name, "res_id": id_,
                     "res_field": field.name, "content": value}
                )  # fmt: skip
        if to_create:
            attachments.create(to_create)

    def _default_prefetch(self) -> bool:
        return False

    def _default_copy(self) -> bool:
        return True

    def sa_type(self) -> sa.types.TypeEngine[Any]:
        return sa.LargeBinary()

    def convert_to_cache(self, value: Any, record: BaseModel, validate: bool = True) -> Any:
        if value is None or value is False:
            return None
        if isinstance(value, str):
            return base64.b64decode(value)
        return bytes(value)

    def convert_from_column(self, value: Any) -> Any:
        return None if value is None else bytes(value)


# ================================================================ relational fields


class _Relational(Field[Any]):
    relational = True
    _extra_attrs: ClassVar[dict[str, Any]] = {"comodel_name": None, "domain": None, "context": None}
    context: dict[str, Any] | None

    def setup_full(self, model_cls: type[BaseModel], registry: Registry) -> None:
        if not self.related and self.comodel_name not in registry:
            raise TypeError(f"{self}: unknown comodel {self.comodel_name!r}")
        super().setup_full(model_cls, registry)  # a related field gets its comodel here

    def _related_attrs(self) -> tuple[str, ...]:
        return (*super()._related_attrs(), "comodel_name")


class _LazyPrefetch:
    """Prefetch ids of a relational value: the field's cached values over the parent's
    prefetch set, evaluated only when the ORM actually needs to fetch."""

    __slots__ = ("field", "ids", "transaction")

    def __init__(self, field: Field[Any], ids: Iterable[Any], transaction: Any) -> None:
        self.field = field
        self.ids = ids
        self.transaction = transaction

    def __iter__(self) -> Iterator[Any]:
        field_cache = self.transaction.cache.get(self.field, {})
        seen: set[Any] = set()
        many = self.field.type != "many2one"
        for id_ in self.ids:
            value = field_cache.get(id_)
            if not value:
                continue
            for target in value if many else (value,):
                if target not in seen:
                    seen.add(target)
                    yield target


class Many2one(_Relational):
    """Reference to one record of ``comodel_name``: an integer column with a foreign key.

    ``ondelete`` is ``"set null"`` (default), ``"restrict"`` or ``"cascade"``.
    """

    type = "many2one"
    _extra_attrs: ClassVar[dict[str, Any]] = {
        **_Relational._extra_attrs,
        "ondelete": None,
        "same_company": False,
        "lanes": None,
    }
    ondelete: str
    same_company: bool
    """The linked record must belong to the record's company (or to none): checked in batch
    by ``create`` and ``write``. On a ``per_company`` field, to the current company."""
    lanes: str | None
    """Name of the method that gives the columns of a board grouped by this field: called with
    the board's domain, it returns records of the comodel, each of which has its column, in
    that order, also when no card is in it (the stages of a pipeline)."""

    def __init__(
        self, comodel_name: str | None = None, string: str | None = None, **kwargs: Any
    ) -> None:
        if comodel_name is not None:
            kwargs["comodel_name"] = comodel_name
        super().__init__(string, **kwargs)

    def setup_base(self, model_cls: type[BaseModel], name: str) -> None:
        super().setup_base(model_cls, name)
        if self.ondelete is None:
            self.ondelete = "set null" if not self.required else "restrict"
        if self.ondelete not in {"set null", "restrict", "cascade"}:
            raise TypeError(f"{self}: invalid ondelete {self.ondelete!r}")
        if self.ondelete == "set null" and self.required and self.store:
            raise TypeError(f"{self}: a required Many2one cannot use ondelete='set null'")

    def sa_type(self) -> sa.types.TypeEngine[Any]:
        return sa.Integer()

    def convert_to_cache(self, value: Any, record: BaseModel, validate: bool = True) -> Any:
        if value is None or value is False:
            return None
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        if isinstance(value, tuple | list) and value:  # (id, name) pairs from clients
            return value[0]
        records: Any = value
        if hasattr(records, "_ids"):
            if records._name != self.comodel_name:
                raise ValueError(f"{self}: expected a {self.comodel_name} record, got {records!r}")
            if len(records._ids) > 1:
                raise ValueError(f"{self}: expected a single record, got {records!r}")
            return records._ids[0] if records._ids else None
        if hasattr(value, "origin"):  # NewId
            return value
        raise ValueError(f"{self}: invalid value {value!r}")

    def convert_to_record(self, value: Any, record: BaseModel) -> Any:
        env = record.env
        comodel = record.pool[self.comodel_name]
        if value is None:
            return comodel._browse(env, (), ())
        return comodel._browse(
            env, (value,), _LazyPrefetch(self, record._prefetch_ids, env.transaction)
        )

    def convert_to_read(self, value: Any, record: BaseModel) -> Any:
        if not value:
            return None
        id_ = value.id
        # a record in memory has no id to tell: the one it was made from, if any
        return id_ if type(id_) is int else getattr(id_, "origin", None)

    def convert_to_write(self, value: Any, record: BaseModel) -> Any:
        return value.id if value else None


class _X2many(_Relational):
    has_column = False

    def null(self) -> Any:
        return ()

    def _default_prefetch(self) -> bool:
        return False

    def convert_to_cache(self, value: Any, record: BaseModel, validate: bool = True) -> Any:
        if value is None or value is False:
            return ()
        if hasattr(value, "_ids"):
            return tuple(value._ids)
        if isinstance(value, list | tuple) and all(not isinstance(v, list | tuple) for v in value):
            return tuple(value)
        # commands: apply them to the current value (in-memory records only)
        return record._apply_commands_in_memory(self, normalize_commands(value))

    def convert_to_record(self, value: Any, record: BaseModel) -> Any:
        prefetch = _LazyPrefetch(self, record._prefetch_ids, record.env.transaction)
        return record.env[self.comodel_name]._browse(record.env, value, prefetch)

    def convert_to_read(self, value: Any, record: BaseModel) -> Any:
        return list(value.ids)

    def convert_to_onchange(self, value: Any, record: BaseModel) -> list[Any]:
        """The records as a form gets them: ids, and the values of those that do not exist yet
        (rows a default or an ``@api.onchange`` method adds)."""
        rows: list[Any] = []
        inverse = getattr(self, "inverse_name", None)
        for child in value:
            if type(child.id) is int:
                rows.append(child.id)
            elif origin := getattr(child.id, "origin", None):
                rows.append(origin)
            else:
                found = {
                    name: field.convert_to_read(child[name], child)
                    for name, field in child._fields.items()
                    if name not in (inverse, "id", "create_uid", "create_date", "write_uid",
                                    "write_date") and not field.groups
                    and field.type not in ("one2many", "binary")
                    and (field.column or field.related)
                }  # fmt: skip
                rows.append({k: v for k, v in found.items() if v not in (None, False, "", [])})
        return rows

    def convert_to_write(self, value: Any, record: BaseModel) -> Any:
        return [("set", 0, list(value.ids))]


class One2many(_X2many):
    """The records of ``comodel_name`` whose Many2one ``inverse_name`` points to this record."""

    type = "one2many"
    _extra_attrs: ClassVar[dict[str, Any]] = {**_Relational._extra_attrs, "inverse_name": None}

    def __init__(
        self,
        comodel_name: str | None = None,
        inverse_name: str | None = None,
        string: str | None = None,
        **kwargs: Any,
    ) -> None:
        if comodel_name is not None:
            kwargs["comodel_name"] = comodel_name
        if inverse_name is not None:
            kwargs["inverse_name"] = inverse_name
        super().__init__(string, **kwargs)

    def _default_copy(self) -> bool:
        return False

    def setup_full(self, model_cls: type[BaseModel], registry: Registry) -> None:
        super().setup_full(model_cls, registry)
        if self.store and not self.related:
            inverse = registry[self.comodel_name]._fields.get(self.inverse_name)
            if (
                inverse is None
                or inverse.type != "many2one"
                or inverse.comodel_name != self.model_name
            ):
                raise TypeError(
                    f"{self}: inverse {self.comodel_name}.{self.inverse_name} must be a "
                    f"Many2one to {self.model_name}"
                )

    def _related_attrs(self) -> tuple[str, ...]:
        return (*super()._related_attrs(), "inverse_name")


class Many2many(_X2many):
    """Links to any number of ``comodel_name`` records through a relation table.

    The table defaults to ``<table1>_<table2>_rel`` (sorted) with columns ``<model table>_id``
    and ``<comodel table>_id``; give ``relation``/``column1``/``column2`` to choose them.
    """

    type = "many2many"
    _extra_attrs: ClassVar[dict[str, Any]] = {
        **_Relational._extra_attrs,
        "relation": None,
        "column1": None,
        "column2": None,
    }

    def __init__(
        self,
        comodel_name: str | None = None,
        relation: str | None = None,
        column1: str | None = None,
        column2: str | None = None,
        string: str | None = None,
        **kwargs: Any,
    ) -> None:
        given = {
            "comodel_name": comodel_name,
            "relation": relation,
            "column1": column1,
            "column2": column2,
        }
        kwargs.update({key: value for key, value in given.items() if value is not None})
        super().__init__(string, **kwargs)

    def setup_full(self, model_cls: type[BaseModel], registry: Registry) -> None:
        super().setup_full(model_cls, registry)
        if self.related or not self.store:
            return
        table = model_cls._table
        cotable = registry[self.comodel_name]._table
        if not self.relation:
            if table == cotable:
                raise TypeError(
                    f"{self}: a Many2many to the same model needs relation=, column1=, column2="
                )
            first, second = sorted([table, cotable])
            self.relation = f"{first}_{second}_rel"
        if not self.column1:
            self.column1 = f"{table}_id"
        if not self.column2:
            self.column2 = f"{cotable}_id"
        if self.column1 == self.column2:
            raise TypeError(f"{self}: column1 and column2 must differ")

    def _related_attrs(self) -> tuple[str, ...]:
        return (*super()._related_attrs(), "relation", "column1", "column2")
