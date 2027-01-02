# SPDX-License-Identifier: Apache-2.0
"""Model base classes and the recordset API.

Addon code subclasses :class:`Model`, :class:`TransientModel` or :class:`AbstractModel` to
*define* models. Those classes are never instantiated directly: a :class:`~modora.orm.Registry`
composes one concrete class per model from all installed definitions, and instances of the
concrete class are **recordsets**, an immutable ordered sequence of ids bound to an
:class:`~modora.orm.Environment`.
"""

from __future__ import annotations

import itertools
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any, ClassVar, NoReturn, Self, cast

import sqlalchemy as sa

from modora.db import errors as db_errors
from modora.db.functions import (
    date_trunc,
    in_ids,
    insert_returning_ids,
    local_time,
    update_rows,
)
from modora.exceptions import AccessError, MissingError, UserError, ValidationError
from modora.orm import api, custom_fields, duplicates, events, guards
from modora.orm import fields as f
from modora.orm.client import ClientMethods
from modora.orm.commands import normalize_commands
from modora.orm.domains import (
    TRUE,
    And,
    Cond,
    Matches,
    Node,
    Not,
    Or,
    Query,
    _field_sql,
    normalize,
    parse,
    paths_in,
)
from modora.orm.environment import Environment, NewId
from modora.tools.i18n import _, registry_catalog

if TYPE_CHECKING:
    from modora.orm.registry import Registry

__all__ = [
    "AbstractModel",
    "BaseModel",
    "Constraint",
    "Guard",
    "Index",
    "Model",
    "TransientModel",
    "UniqueIndex",
]

PREFETCH_MAX = f.PREFETCH_MAX
MAGIC_FIELDS = ("create_uid", "create_date", "write_uid", "write_date")
#: What they are called where users pick fields (custom filters and groups, exports).
MAGIC_LABELS = {
    "create_uid": "Created by",
    "create_date": "Created",
    "write_uid": "Changed by",
    "write_date": "Changed",
}
_definition_counter = itertools.count()  # orders model definitions by creation
_AGGREGATES = {"sum", "avg", "min", "max", "count", "count_distinct", "bool_and", "bool_or"}


def _user_defaults(model: BaseModel) -> dict[str, Any]:
    """The ``sys.field_default`` values for ``model``'s user and company (base addon)."""
    from modora.addons.base.models.sys_defaults import field_defaults

    return field_defaults(model)


class Constraint:
    """A SQL ``CHECK`` constraint declared as a model attribute::

    _check_quantity = models.Constraint("quantity >= 0", "Quantity cannot be negative.")

    The constraint is named ``<table>_<attribute>`` (without the leading underscore); the
    message is raised as a :class:`ValidationError` when the database rejects a row.
    """

    def __init__(self, check: str, message: str | None = None) -> None:
        self.check = check
        self.message = message


class Guard:
    """A change the database refuses, whoever makes it (:mod:`modora.orm.guards`)::

        _final = models.Guard(
            "update delete", "OLD.state = 'posted'", "A posted entry does not change."
        )

    ``operations`` are ``insert``, ``update`` and ``delete``, one or several with spaces between.
    A row is refused when ``condition`` holds: SQL that both databases understand, over ``OLD``
    (not for an insert) and ``NEW`` (not for a deletion), which may look at other tables in a
    subquery. ``{changed:name,date}`` stands for "one of these columns changes". Code of the
    ORM is refused like any other, and gets ``message`` as a :class:`ValidationError`.

    Look before you write, too: a guard cannot say which record it is about, and on PostgreSQL
    the transaction has to be rolled back.
    """

    def __init__(self, operations: str, condition: str, message: str) -> None:
        self.operations = tuple(operations.split())
        if not self.operations or set(self.operations) - set(guards.OPERATIONS):
            raise TypeError(f"a guard is for {', '.join(guards.OPERATIONS)}, not {operations!r}")
        self.condition = condition
        self.message = message


class Index:
    """An index declared as a model attribute: ``_name_date_idx = models.Index("name", "date")``.

    ``where`` adds a partial-index condition (SQL text, written by the developer).
    """

    unique: ClassVar[bool] = False

    def __init__(self, *columns: str, where: str | None = None, message: str | None = None) -> None:
        if not columns:
            raise TypeError("an index needs at least one column")
        self.columns = columns
        self.where = where
        self.message = message


class UniqueIndex(Index):
    """A unique index; ``message`` is raised as a :class:`ValidationError` on duplicates."""

    unique = True


ONE2MANY_PREFETCH_PARENTS = 100
"""Reading a one2many of at most this many records also loads the children's columns."""


def _ordered_unique(ids: Iterable[Any]) -> tuple[Any, ...]:
    return tuple(dict.fromkeys(ids))


class BaseModel(ClientMethods):
    """Base of all models. Holds the recordset API; see the module docstring."""

    __slots__ = ("_ids", "_prefetch_ids", "env")

    # ---- definition attributes (set by model definitions)
    _name: ClassVar[str] = ""
    _inherit: ClassVar[str | Sequence[str] | None] = None
    _inherits: ClassVar[Mapping[str, str]] = {}
    _description: ClassVar[str | None] = None
    _order: ClassVar[str] = "id"
    _rec_name: ClassVar[str | None] = None
    _table: ClassVar[str] = ""
    _log_access: ClassVar[bool] = True
    _audit: ClassVar[bool] = False
    """Deleting records of the model is recorded in the audit log (``sys.audit``)."""
    _custom_fields: ClassVar[bool] = False
    """The model has a ``custom`` JSON column and takes custom fields (``sys.custom_field``)."""
    _follow_changes: ClassVar[bool] = True
    """Whether changes are told to the clients showing records of the model (``records:<model>``
    on the bus). Models that announce their own changes, message by message, turn it off."""
    _job_methods: ClassVar[frozenset[str] | None] = None
    """The only methods jobs may call on the model, when it must not take just any (a job can
    name private methods); ``None``: no limit."""
    _personal_data: ClassVar[bool] = False
    #: Whether something else than ``.po`` files translates the records of the modules' data
    #: (the names of countries come from CLDR).
    _own_translations: ClassVar[bool] = False
    """Records describe people: their data can be exported and erased
    (``modora.addons.base.models.sys_privacy``; implement :meth:`_erase_personal_data`)."""
    _duplicate_keys: ClassVar[Mapping[str, str]] = {}
    """Fields identifying a record and how they compare: ``{"email": "email", "phone":
    "phone", "name": "name"}`` (:mod:`modora.orm.duplicates`, :meth:`find_duplicates`)."""
    _search_fields: ClassVar[Sequence[str]] = ()
    """Stored text columns the records are found by in the search over everything (Ctrl+K in
    the web client), by any part of them, through a search index (:mod:`~modora.orm.search_index`)."""
    _parent_name: ClassVar[str] = "parent_id"
    _abstract: ClassVar[bool] = True
    _transient: ClassVar[bool] = False
    _transient_max_hours: ClassVar[float] = 1.0
    _virtual: ClassVar[bool] = False
    """The records are the rows of a query, not of a table (:class:`QueryModel`)."""
    _module: ClassVar[str | None] = None

    # ---- set by the registry on concrete classes
    pool: ClassVar[Registry]
    _fields: ClassVar[dict[str, f.Field[Any]]] = {}
    _sa_table: ClassVar[sa.Table]
    _definitions: ClassVar[tuple[type, ...]] = ()

    env: Environment
    _ids: tuple[Any, ...]
    _prefetch_ids: Iterable[Any]

    id = f.Id()
    display_name = f.Char(
        compute="_compute_display_name", string="Display name", search="_search_display_name"
    )

    if TYPE_CHECKING:
        # Models are composed per database at runtime: fields and methods added by other
        # modules are unknown to type checkers, so attribute access on records is untyped.
        def __getattr__(self, name: str) -> Any: ...

        def __setattr__(self, name: str, value: Any) -> None: ...

    _definition_index: ClassVar[int] = 0

    # ================================================================ construction
    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        cls._definition_index = next(_definition_counter)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        raise TypeError("recordsets are created through an environment: env['model.name']")

    @classmethod
    def _browse(cls, env: Environment, ids: tuple[Any, ...], prefetch_ids: Iterable[Any]) -> Self:
        records = object.__new__(cls)
        records.env = env
        records._ids = ids
        records._prefetch_ids = prefetch_ids
        return records

    @api.private
    def browse(self, ids: Any = ()) -> Self:
        """Records of this model with the given ids (no query; use :meth:`exists` to check)."""
        if ids is None or ids is False:
            result: tuple[Any, ...] = ()
        elif isinstance(ids, int | NewId) and not isinstance(ids, bool):
            result = (ids,)
        else:
            result = tuple(cast(Iterable[Any], ids))
        return self._browse(self.env, result, result)

    # ================================================================ recordset protocol
    @property
    def ids(self) -> list[Any]:
        return list(self._ids)

    def __iter__(self) -> Iterator[Self]:
        cls, env, prefetch = type(self), self.env, self._prefetch_ids
        for id_ in self._ids:
            record = object.__new__(cls)
            record.env = env
            record._ids = (id_,)
            record._prefetch_ids = prefetch
            yield record

    def __reversed__(self) -> Iterator[Self]:
        return iter(self.browse(tuple(reversed(self._ids))).with_prefetch(self._prefetch_ids))

    def __len__(self) -> int:
        return len(self._ids)

    def __bool__(self) -> bool:
        return bool(self._ids)

    def __contains__(self, item: Any) -> bool:
        if isinstance(item, BaseModel):
            if item._name != self._name:
                raise TypeError(f"cannot test {item._name} records in {self._name} records")
            return len(item._ids) == 1 and item._ids[0] in self._ids
        return item in self._ids

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, str):
            return self._fields[key].__get__(self)
        if isinstance(key, slice):
            return self._browse(self.env, self._ids[key], self._prefetch_ids)
        return self._browse(self.env, (self._ids[key],), self._prefetch_ids)

    def __setitem__(self, key: str, value: Any) -> None:
        self._fields[key].__set__(self, value)

    def _check_same_model(self, other: Any) -> None:
        if not isinstance(other, BaseModel) or other._name != self._name:
            raise TypeError(f"cannot combine {self._name} records with {other!r}")

    def __or__(self, other: BaseModel) -> Self:
        self._check_same_model(other)
        ids = _ordered_unique(itertools.chain(self._ids, other._ids))
        return self._browse(self.env, ids, ids)

    def __and__(self, other: BaseModel) -> Self:
        self._check_same_model(other)
        keep = set(other._ids)
        ids = _ordered_unique(i for i in self._ids if i in keep)
        return self._browse(self.env, ids, self._prefetch_ids)

    def __sub__(self, other: BaseModel) -> Self:
        self._check_same_model(other)
        drop = set(other._ids)
        ids = tuple(i for i in self._ids if i not in drop)
        return self._browse(self.env, ids, self._prefetch_ids)

    def __add__(self, other: BaseModel) -> Self:
        self._check_same_model(other)
        ids = self._ids + other._ids
        return self._browse(self.env, ids, ids)

    # Recordsets compare as sets of records: same model, same ids, in any order.
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, BaseModel):
            return NotImplemented
        return self._name == other._name and set(self._ids) == set(other._ids)

    def __ne__(self, other: object) -> bool:
        result = self.__eq__(other)
        return result if result is NotImplemented else not result

    def __le__(self, other: BaseModel) -> bool:
        self._check_same_model(other)
        return set(self._ids) <= set(other._ids)

    def __lt__(self, other: BaseModel) -> bool:
        self._check_same_model(other)
        return set(self._ids) < set(other._ids)

    def __ge__(self, other: BaseModel) -> bool:
        self._check_same_model(other)
        return set(self._ids) >= set(other._ids)

    def __gt__(self, other: BaseModel) -> bool:
        self._check_same_model(other)
        return set(self._ids) > set(other._ids)

    def __hash__(self) -> int:
        return hash((self._name, frozenset(self._ids)))

    def __repr__(self) -> str:
        return f"{self._name}{self._ids!r}"

    # ================================================================ environment variants
    @api.private
    def with_env(self, env: Environment) -> Self:
        return self._browse(env, self._ids, self._prefetch_ids)

    @api.private
    def sudo(self, flag: bool = True) -> Self:
        """The same records in a superuser environment (access checks bypassed)."""
        return self.with_env(self.env(su=flag))

    @api.private
    def with_user(self, user: int | BaseModel) -> Self:
        """The same records as another user (not superuser)."""
        return self.with_env(self.env(user=user, su=False))

    @api.private
    def with_context(self, *args: Mapping[str, Any], **kwargs: Any) -> Self:
        """The same records with a context: ``with_context(ctx)`` replaces it,
        ``with_context(key=value)`` updates it."""
        context = dict(args[0] if args else self.env.context)
        context.update(kwargs)
        return self.with_env(self.env(context=context))

    @api.private
    def with_company(self, company: int | BaseModel) -> Self:
        """The same records with ``company`` first in ``allowed_company_ids``."""
        company_id = company if isinstance(company, int) else company.id
        allowed = [
            company_id,
            *(c for c in self.env.context.get("allowed_company_ids", ()) if c != company_id),
        ]
        return self.with_context(allowed_company_ids=allowed)

    @api.private
    def with_prefetch(self, prefetch_ids: Iterable[Any] | None = None) -> Self:
        return self._browse(
            self.env, self._ids, self._ids if prefetch_ids is None else prefetch_ids
        )

    @api.private
    def with_delay(
        self,
        *,
        priority: int = 10,
        eta: Any = None,
        queue: str = "default",
        max_retries: int = 5,
        description: str | None = None,
    ) -> Any:
        """Call a method later, in a job worker: ``records.with_delay().action_send()``
        queues a ``sys.job`` (returned by the call) that runs ``action_send()`` on these
        records, as this user, once ``eta`` (a datetime, timedelta or seconds) has passed.
        Arguments must be JSON values or recordsets (:mod:`modora.jobs`)."""
        from modora.jobs import DelayedRecordset

        return DelayedRecordset(
            self,
            {"priority": priority, "eta": eta, "queue": queue, "max_retries": max_retries,
             "description": description},
        )  # fmt: skip

    # ================================================================ recordset operations
    @api.private
    def ensure_one(self) -> Self:
        """Return ``self`` if it holds exactly one record, else raise ``ValueError``."""
        if len(self._ids) != 1:
            raise ValueError(f"expected a single record, got {self!r}")
        return self

    @api.private
    def exists(self) -> Self:
        """The records of ``self`` that still exist in the database (one query)."""
        real = [i for i in self._ids if type(i) is int]
        if not real:
            return self
        table = self._sa_table
        found: set[int] = set()
        for chunk in itertools.batched(real, 10_000, strict=False):
            stmt = sa.select(table.c.id).where(in_ids(table.c.id, chunk))
            found.update(self.env.cr.execute(stmt).scalars().all())
        ids = tuple(i for i in self._ids if type(i) is not int or i in found)
        return self._browse(self.env, ids, self._prefetch_ids)

    @api.private
    def filtered(self, func: str | Callable[[Self], Any]) -> Self:
        """Records for which ``func(record)`` is truthy; a string is a field path."""
        if isinstance(func, str):
            path = func
            func = lambda record: any(record.mapped(path))  # noqa: E731
        ids = tuple(record._ids[0] for record in self if func(record))
        return self._browse(self.env, ids, self._prefetch_ids)

    @api.private
    def filtered_domain(self, domain: Any) -> Self:
        """Records matching ``domain``, evaluated with one query on their ids."""
        if not self:
            return self
        matching = set(self.search([("id", "in", list(self._ids)), *list(domain)])._ids)
        ids = tuple(i for i in self._ids if i in matching)
        return self._browse(self.env, ids, self._prefetch_ids)

    @api.private
    def mapped(self, func: str | Callable[[Self], Any]) -> Any:
        """Apply ``func`` to every record, or follow a dotted field path.

        For a path ending on a relational field the result is a recordset (the union of the
        values); otherwise it is a list of values.
        """
        if not isinstance(func, str):
            return [func(record) for record in self]
        records: BaseModel = self
        names = func.split(".")
        for name in names[:-1]:
            records = records._mapped_relational(name)
        last = names[-1]
        field = records._fields[last]
        if field.relational:
            return records._mapped_relational(last)
        return field.values_of(records)

    def _mapped_relational(self, name: str) -> BaseModel:
        field = self._fields[name]
        if not field.relational:
            raise ValueError(f"{field} is not relational")
        ids: list[Any] = []
        for record in self:
            ids.extend(field.__get__(record)._ids)
        unique = _ordered_unique(ids)
        return self.env[field.comodel_name]._browse(self.env, unique, unique)

    @api.private
    def sorted(self, key: str | Callable[[Self], Any] | None = None, reverse: bool = False) -> Self:
        """Records sorted by ``key`` (a function or a field name), or by the model order."""
        if key is None:
            if not self or any(type(i) is not int for i in self._ids):
                ids = self._ids[::-1] if reverse else self._ids
                return self._browse(self.env, ids, self._prefetch_ids)
            ordered = self.search([("id", "in", list(self._ids))])._ids
            ids = tuple(reversed(ordered)) if reverse else ordered
            return self._browse(self.env, ids, self._prefetch_ids)
        if isinstance(key, str):
            name = key

            def sort_key(record: BaseModel) -> Any:
                value = record[name]
                return (value is None, value if value is not None else 0)

        else:
            sort_key = key  # type: ignore[assignment]
        ids = tuple(r._ids[0] for r in sorted(self, key=sort_key, reverse=reverse))
        return self._browse(self.env, ids, self._prefetch_ids)

    @api.private
    def grouped(self, key: str | Callable[[Self], Any]) -> dict[Any, Self]:
        """Partition the records: ``{key value: records}`` in first-seen order."""
        getter = (lambda record: record[key]) if isinstance(key, str) else key
        groups: dict[Any, list[Any]] = {}
        for record in self:
            groups.setdefault(getter(record), []).append(record._ids[0])
        return {
            value: self._browse(self.env, tuple(ids), self._prefetch_ids)
            for value, ids in groups.items()
        }

    # ================================================================ display name
    @api.depends(lambda model: [model._rec_name] if model._rec_name else [])
    def _compute_display_name(self) -> None:
        rec_name = self._rec_name
        field = self._fields.get(rec_name) if rec_name else None
        for record in self:
            value = field.__get__(record) if field else None
            if field is not None and field.relational:
                value = value.display_name if value else None
            record.display_name = str(value) if value else f"{record._name},{record._ids[0]}"

    def _search_display_name(self, operator: str, value: Any) -> list[Any]:
        """``display_name`` is searched through the name field (``_rec_name``)."""
        rec_name = self._rec_name
        if not rec_name or rec_name not in self._fields or not self._fields[rec_name].store:
            raise ValueError(f"{self._name}.display_name cannot be searched: no stored name field")
        return [(rec_name, operator, value)]

    # ================================================================ access control
    def _access_info(self, operation: str) -> tuple[bool, Node | None]:
        """(allowed, record rule) for the current user; ``None`` rule means all records. With an
        audience (:attr:`Environment.audience`), what the user and each of them may do."""
        env = self.env
        if env.su or "sys.access" not in self.pool:
            return True, None
        key = ("access", self._name, env.uid, operation, env.reach)
        cache = env.transaction.access_cache
        if key not in cache:
            access = env(su=True)["sys.access"]
            found = access._compute_access(self._name, env.uid, operation)
            if env.audience:
                found = access._narrow_access(found, self._name, env.audience, operation)
            cache[key] = found
        return cache[key]

    @api.private
    def check_access(self, operation: str) -> None:
        """Raise :class:`AccessError` unless the user may ``operation`` these records.

        ``operation`` is ``create``, ``read``, ``write`` or ``unlink``. Checks the model
        permission, then (for non-empty recordsets) the record rules, with one query.
        """
        allowed, rule = self._access_info(operation)
        if not allowed:
            raise AccessError(
                _(
                    "You are not allowed to {operation} '{value}' records.",
                    operation=operation,
                    value=self._description or self._name,
                )
            )
        real = [i for i in self._ids if type(i) is int]
        if rule is None or not real:
            return
        self._flush_rule(rule)
        # under one rule for both, what was read needs no other check
        same = rule == self._access_info("read")[1]
        operation_seen = "read" if same else operation
        seen = self._seen(operation_seen)
        real = [i for i in real if i not in seen]
        if not real:
            return
        query = Query(self)
        stmt = query.select(
            [query.table.c.id], And((parse([("id", "in", real)]), rule)), order=False
        )
        permitted = set(self.env.cr.execute(stmt).scalars().all())
        if operation_seen == "read":
            self._mark_seen(permitted)
        else:
            seen.update(permitted)
        if len(permitted) < len(set(real)):
            raise AccessError(
                _(
                    "You are not allowed to {operation} some '{value}' records ({permitted}).",
                    operation=operation,
                    value=self._description or self._name,
                    permitted=sorted(set(real) - permitted)[:10],
                )
            )

    def _flush_rule(self, rule: Node) -> None:
        """Write the computed values ``rule`` looks at: records are checked in the database."""
        transaction = self.env.transaction
        if not transaction.dirty and not any(transaction.tocompute.values()):
            return
        root = transaction.root_env
        for path in paths_in(rule):
            model: BaseModel = self
            for name in path.split("."):
                field = model._fields.get(name)
                if field is None:
                    break
                owner = root[model._name]
                # what is being computed right now is not pending
                waiting = transaction.tocompute.get(field, set())
                if waiting := waiting - transaction.protected.get(field, set()):
                    owner._recompute_field(field, waiting)
                if transaction.dirty.get(field):
                    owner._flush([field])
                if not field.comodel_name:
                    break
                model = root[field.comodel_name]

    def _seen(self, operation: str = "read") -> set[int]:
        """Records of the model that a query of this transaction found under the user's rule
        for ``operation``, as long as nothing was written since."""
        env = self.env
        cache = env.transaction.access_cache
        changes, by_user = cache.get(("seen",), (None, {}))
        if changes != env.cr.changes:
            by_user = {}
            cache[("seen",)] = (env.cr.changes, by_user)
        return by_user.setdefault((self._name, env.uid, env.reach, operation), set())

    def _mark_seen(self, ids: Iterable[int]) -> None:
        """A query found ``ids`` under the user's read rule: they need no other check."""
        env = self.env
        if env.su:
            return
        found = set(ids)
        self._seen().update(found)
        key = ("readable", self._name, env.uid, env.reach)
        env.transaction.access_cache.setdefault(key, set()).update(found)

    def _verified_ids(self) -> set[int]:
        """The records of the model the user was found to be allowed to read."""
        env = self.env
        key = ("readable", self._name, env.uid, env.reach)
        verified = env.transaction.access_cache.get(key)
        if verified is None:
            verified = env.transaction.access_cache[key] = set()
        return verified

    def _check_readable(self, id_: int) -> None:
        """Raise unless the (non-superuser) user may read record ``id_``.

        Cached values are shared by every environment of the transaction, so reads check the
        record rules once per record and user, in batches over the prefetch set.
        """
        verified = self._verified_ids()
        if id_ in verified:
            return
        allowed, rule = self._access_info("read")
        if not allowed:
            raise AccessError(
                _(
                    "You are not allowed to read '{value}' records.",
                    value=self._description or self._name,
                )
            )
        batch = [id_]
        for other in self._prefetch_ids:
            if len(batch) >= PREFETCH_MAX:
                break
            if type(other) is int and other not in verified and other != id_:
                batch.append(other)
        if rule is None:
            verified.update(batch)
            return
        self._flush_rule(rule)
        query = Query(self)
        stmt = query.select(
            [query.table.c.id], And((parse([("id", "in", batch)]), rule)), order=False
        )
        verified.update(self.env.cr.execute(stmt).scalars().all())
        if id_ not in verified:
            self._raise_unreadable(self._fields["id"])

    def _check_field_access(self, names: Iterable[str], operation: str) -> None:
        env = self.env
        if env.su:
            return
        for name in names:
            field = self._fields.get(name)
            if field is None:
                continue
            if field.private or (field.groups and not self._user_in_groups(field.groups)):
                raise AccessError(
                    _(
                        "You are not allowed to {operation} the field '{field}'.",
                        operation=operation,
                        field=field.string,
                    )
                )

    def _check_domain_access(self, node: Node) -> None:
        """Raise unless the user may read every field the domain mentions, so a search cannot
        reveal the values of fields hidden by ``groups=`` or ``private=True``."""
        if isinstance(node, Not):
            self._check_domain_access(node.child)
        elif isinstance(node, And | Or):
            for child in node.children:
                self._check_domain_access(child)
        elif isinstance(node, Matches):
            self._check_field_access(self._search_fields, "search")
        elif isinstance(node, Cond):
            model: BaseModel = self
            parts = node.path.split(".")
            for index, part in enumerate(parts):
                field = model._fields.get(part)
                if field is None:
                    return
                if field.private or field.groups:
                    model._check_field_access([part], "search")
                if not field.relational:
                    return
                model = self.env[field.comodel_name]
                if index == len(parts) - 1 and node.operator in ("any", "not any"):
                    model._check_domain_access(parse(node.value))

    def _user_in_groups(self, groups: str) -> bool:
        env = self.env
        if env.su:
            return True
        key = ("groups", env.uid, groups, env.audience)
        cache = env.transaction.access_cache
        if key not in cache:
            access = env(su=True)["sys.access"]
            group_ids = access._user_group_ids(env.uid)
            found = (access._group_id(xml_id.strip()) for xml_id in groups.split(","))
            wanted = {group_id for group_id in found if group_id is not None}
            cache[key] = bool(wanted & group_ids) and all(
                wanted & access._user_group_ids(uid) for uid in env.audience
            )
        return cache[key]

    def _raise_unreadable(self, field: f.Field[Any]) -> None:
        if not self.sudo().exists():
            raise MissingError(
                _("Record does not exist or has been deleted: {value!r}", value=self)
            )
        raise AccessError(
            _(
                "You are not allowed to read {value!r} (field {field}).",
                value=self,
                field=field.name,
            )
        )

    # ================================================================ fetching
    def _prefetch_batch(self, field: f.Field[Any]) -> list[int]:
        """Ids to fetch together with ``self``: real, not cached for ``field``."""
        id_ = self._ids[0]
        transaction = self.env.transaction
        field_cache = transaction.cache[field]
        pending = transaction.tocompute.get(field, ())
        batch = [id_]
        seen = {id_}
        for other in self._prefetch_ids:
            if len(batch) >= PREFETCH_MAX:
                break
            if (
                type(other) is int
                and other not in seen
                and other not in field_cache
                and other not in pending
            ):
                seen.add(other)
                batch.append(other)
        return batch

    def _missing_in_prefetch(self, field: f.Field[Any]) -> Self:
        """``self`` plus records of the prefetch set to compute ``field`` for in the same batch."""
        id_ = self._ids[0]
        real = type(id_) is int
        transaction = self.env.transaction
        field_cache = transaction.cache[field]
        protected = transaction.protected.get(field, ())
        batch = [id_]
        seen = {id_}
        for other in self._prefetch_ids:
            if len(batch) >= PREFETCH_MAX:
                break
            if (
                (type(other) is int) == real
                and other not in seen
                and other not in field_cache
                and other not in protected
            ):
                seen.add(other)
                batch.append(other)
        return self._browse(self.env, tuple(batch), self._prefetch_ids)

    def _fetch_field(self, field: f.Field[Any]) -> None:
        """Load ``field`` (and the other prefetchable columns) for ``self``'s prefetch batch."""
        if field.column and field.prefetch:
            to_fetch = [x for x in self._fields.values() if x.column and x.prefetch]
        else:
            to_fetch = [field]
        self.browse(self._prefetch_batch(field))._fetch_fields(to_fetch)

    def _fetch_fields(self, fields: Sequence[f.Field[Any]]) -> None:
        """Load ``fields`` of ``self`` from the database into the cache (batched queries)."""
        real = [i for i in self._ids if type(i) is int]
        if not real:
            return
        transaction = self.env.transaction
        columns = [x for x in fields if x.column]
        if columns:
            _allowed, rule = self._access_info("read")
            query = Query(self)
            table = query.table
            selected = [table.c.id, *(table.c[x.name] for x in columns)]
            for chunk in itertools.batched(real, 10_000, strict=False):
                condition: Node = parse([("id", "in", list(chunk))])
                if rule is not None:
                    condition = And((condition, rule))
                stmt = query.select(selected, condition, order=False)
                rows = self.env.cr.execute(stmt).all()
                ids = [row[0] for row in rows]
                self._mark_seen(ids)
                for index, field in enumerate(columns, 1):
                    cache = transaction.cache[field]
                    pending = transaction.tocompute.get(field, ())
                    values = [row[index] for row in rows]
                    if field.per_company or (
                        type(field).convert_from_column is not f.Field.convert_from_column
                    ):
                        values = list(map(field.convert_from_column, values))
                    if not cache and not pending:
                        cache.update(zip(ids, values, strict=True))
                    else:  # never overwrite cached (possibly dirty) or pending values
                        for id_, value in zip(ids, values, strict=True):
                            if id_ not in cache and id_ not in pending:
                                cache[id_] = value
        if results := [x for x in fields if x.keyed and x.store]:
            custom_fields.fetch(self.browse(real), results)
        for field in fields:
            if field.type == "one2many" and field.store:
                self._read_one2many(field)
            elif field.type == "many2many" and field.store:
                self._read_many2many(field)

    def _read_one2many(self, field: f.Field[Any]) -> None:
        """Load the children of ``self`` in ``field``. For a few parents (a form, a page) their
        prefetchable columns come in the same query, since they are nearly always read next
        (who wrote them and when is not, and waits until it is asked for);
        for many parents (batch computations) the children are usually cached already, so only
        their ids are read."""
        real = [i for i in self._ids if type(i) is int]
        comodel = self.env[field.comodel_name]
        inverse = field.inverse_name
        query = Query(comodel)
        domain: list[Any] = [(inverse, "in", real)]
        if field.domain:
            domain += list(field.domain)
        # a child given to another parent, not written yet, would still be found here
        dirty, columns = self.env.transaction.dirty, comodel._fields
        asked = {term[0] for term in domain if not isinstance(term, str)}
        if columns[inverse].keyed:
            asked.add(custom_fields.COLUMN)
        if any(name in columns and dirty.get(columns[name]) for name in asked):
            self.env.transaction.root_env[field.comodel_name]._flush()
        node = comodel._search_node(domain, "read")
        table = query.table
        prefetch = [
            x for x in comodel._fields.values()
            if x.column and x.prefetch and x.name != inverse and x.name not in MAGIC_FIELDS
        ] if len(real) <= ONE2MANY_PREFETCH_PARENTS else []  # fmt: skip
        parent = _field_sql(comodel, columns[inverse], table)
        stmt = query.select([table.c.id, parent, *(table.c[x.name] for x in prefetch)], node)
        children: dict[int, list[int]] = {id_: [] for id_ in real}
        transaction = self.env.transaction
        inverse_cache = transaction.cache[comodel._fields[inverse]]
        rows: Any = self.env.cr.execute(stmt).all()
        comodel._mark_seen(row[0] for row in rows)
        child_ids = [row[0] for row in rows]
        for row in rows:
            child_id, parent_id = row[0], row[1]
            children[parent_id].append(child_id)
            inverse_cache.setdefault(child_id, parent_id)
        for index, column in enumerate(prefetch, 2):
            column_cache = transaction.cache[column]
            pending = transaction.tocompute.get(column, ())
            values = [row[index] for row in rows]
            if column.per_company or (
                type(column).convert_from_column is not f.Field.convert_from_column
            ):
                values = list(map(column.convert_from_column, values))
            if not column_cache and not pending:
                column_cache.update(zip(child_ids, values, strict=True))
                continue
            for id_, value in zip(child_ids, values, strict=True):
                # never overwrite cached (possibly dirty) or pending values
                if id_ not in column_cache and id_ not in pending:
                    column_cache[id_] = value
        cache = transaction.cache[field]
        for id_, ids in children.items():
            cache.setdefault(id_, tuple(ids))

    def _read_many2many(self, field: f.Field[Any]) -> None:
        real = [i for i in self._ids if type(i) is int]
        comodel = self.env[field.comodel_name]
        rel = self.pool.relation_tables[field.relation]
        col1, col2 = rel.c[field.column1], rel.c[field.column2]
        query = Query(comodel)
        domain = list(field.domain or [])
        node = comodel._search_node(domain, "read")
        # both may join tables, which the FROM clause is then made of
        where, order_by = query.where(node), query.order_by(None)
        stmt = (
            sa.select(col1, query.table.c.id)
            .select_from(query.from_clause().join(rel, col2 == query.table.c.id))
            .where(in_ids(col1, real), where)
            .order_by(*order_by)
        )
        links: dict[int, list[int]] = {id_: [] for id_ in real}
        for row in self.env.cr.execute(stmt).all():
            source, target = tuple(row)
            links[source].append(target)
        comodel._mark_seen(target for ids in links.values() for target in ids)
        cache = self.env.transaction.cache[field]
        for id_, ids in links.items():
            cache.setdefault(id_, tuple(ids))

    # ================================================================ cache control
    @api.private
    def invalidate_model(self, fnames: Iterable[str] | None = None, flush: bool = True) -> None:
        """Drop cached values of ``fnames`` (all fields if None) for all records of the model."""
        if flush:
            self.flush_model(fnames)
        fields = self._fields.values() if fnames is None else [self._fields[n] for n in fnames]
        self.env.transaction.invalidate(fields)

    @api.private
    def invalidate_recordset(self, fnames: Iterable[str] | None = None, flush: bool = True) -> None:
        """Drop cached values of ``fnames`` (all if None) for the records of ``self``."""
        if flush:
            self.flush_recordset(fnames)
        fields = self._fields.values() if fnames is None else [self._fields[n] for n in fnames]
        self.env.transaction.invalidate(fields, self._ids)

    @api.private
    def flush_model(self, fnames: Iterable[str] | None = None) -> None:
        """Recompute and write pending values of the model (``fnames`` limits the fields)."""
        fields = (
            list(self._fields.values()) if fnames is None else [self._fields[n] for n in fnames]
        )
        root = self.env.transaction.root_env[self._name]
        for field in fields:
            if self.env.transaction.tocompute.get(field):
                root._recompute_field(field)
        root._flush(fields)

    @api.private
    def flush_recordset(self, fnames: Iterable[str] | None = None) -> None:
        """Recompute and write pending values of ``self``."""
        fields = (
            list(self._fields.values()) if fnames is None else [self._fields[n] for n in fnames]
        )
        root = self.env.transaction.root_env[self._name]
        for field in fields:
            pending = self.env.transaction.tocompute.get(field)
            if pending:
                root._recompute_field(field, self._ids)
        root._flush(fields, self._ids)

    def _flush(
        self, fields: Iterable[f.Field[Any]] | None = None, ids: Iterable[Any] | None = None
    ) -> None:
        """Write dirty cached values to the database, batching identical column sets."""
        transaction = self.env.transaction
        wanted = None if ids is None else set(ids)
        if (
            self._name in self.pool.custom.results
            and custom_fields.merge_results(self, wanted)
            and fields is not None
        ):
            fields = [*fields, self._fields[custom_fields.COLUMN]]
        selected = [
            x for x in (fields if fields is not None else self._fields.values()) if x.column
        ]
        rows: dict[int, dict[str, Any]] = defaultdict(dict)
        for field in selected:
            dirty = transaction.dirty.get(field)
            if not dirty:
                continue
            targets = dirty if wanted is None else dirty & wanted
            cache = transaction.cache[field]
            for id_ in targets:
                rows[id_][field.name] = field.convert_to_column(cache[id_])
            dirty.difference_update(targets)
            if not dirty:
                del transaction.dirty[field]
        if not rows:
            return
        table = self._sa_table
        by_columns: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
        for id_, values in rows.items():
            by_columns[tuple(sorted(values))].append({"_id": id_, **values})
        for columns, params in by_columns.items():
            with self._sql_errors():
                update_rows(self.env.cr, table, columns, params)

    def _sql_errors(self) -> Any:
        return _SqlErrors(self)

    # ================================================================ computation
    def _recompute_field(self, field: f.Field[Any], ids: Iterable[Any] | None = None) -> None:
        """Compute stored ``field`` for the records waiting for it (limited to ``ids``)."""
        transaction = self.env.transaction
        pending = transaction.tocompute.get(field)
        if not pending:
            return
        selected = list(pending) if ids is None else [i for i in ids if i in pending]
        if not selected:
            return
        records = transaction.root_env[field.model_name].browse(selected)
        field.compute_value(records)

    def _modified(self, fnames: Iterable[str], created: bool = False) -> None:
        """Invalidate or schedule recomputation of everything depending on ``fnames`` of ``self``.

        ``created`` tells that ``self`` was just inserted: nothing in the database can reference
        those records yet, so reverse lookups skip the query for them.
        """
        if not self._ids:
            return
        fresh = frozenset(self._ids) if created else frozenset()
        in_memory = all(type(i) is not int for i in self._ids)
        triggers = self.pool.field_triggers
        fields = [self._fields[name] for name in fnames]
        if not any(field in triggers for field in fields):
            return
        seen: set[tuple[f.Field[Any], Any]] = set()
        todo: list[tuple[BaseModel, list[f.Field[Any]]]] = [(self, fields)]
        while todo:
            records, changed = todo.pop()
            for field in changed:
                for target, path in triggers.get(field, ()):
                    targets: BaseModel = records
                    for step in reversed(path):
                        skip = fresh if targets._name == self._name else frozenset()
                        targets = targets._inverse_of(step, skip)
                        if not targets:
                            break
                    if in_memory and targets:
                        targets = targets.browse([i for i in targets._ids if type(i) is not int])
                    if not targets:
                        continue
                    marked = targets._mark_to_compute(target, seen)
                    if marked is not None:
                        todo.append((marked, [target]))

    def _inverse_of(self, step: f.Field[Any], skip_db: frozenset[Any] = frozenset()) -> BaseModel:
        """Records of ``step``'s model whose ``step`` value contains records of ``self``.

        Ids in ``skip_db`` are known not to be referenced in the database (just inserted).
        """
        env = self.env
        model = env.transaction.root_env[step.model_name]
        transaction = env.transaction
        found: list[Any] = []
        if step.type == "one2many" and step.store:
            inverse = self._fields[step.inverse_name]
            for record in self.sudo():
                parent: Any = inverse.__get__(record)
                found.extend(parent._ids)
            return model.browse(_ordered_unique(found))
        targets = set(self._ids)
        # records in memory or with pending values: look at the cache
        cache = transaction.cache.get(step, {})
        many = step.type != "many2one"
        dirty = transaction.dirty.get(step, set())
        for id_, value in cache.items():
            if type(id_) is not int or id_ in dirty:
                values = value if many else (value,)
                if any(v in targets for v in values):
                    found.append(id_)
        real = [i for i in self._ids if type(i) is int and i not in skip_db]
        if real and step.store:
            if step.type == "many2one":
                table = model._sa_table
                for chunk in itertools.batched(real, 10_000, strict=False):
                    stmt = sa.select(table.c.id).where(in_ids(table.c[step.name], chunk))
                    found.extend(i for i in env.cr.execute(stmt).scalars().all() if i not in dirty)
            elif step.type == "many2many":
                rel = self.pool.relation_tables[step.relation]
                for chunk in itertools.batched(real, 10_000, strict=False):
                    stmt = sa.select(rel.c[step.column1]).where(in_ids(rel.c[step.column2], chunk))
                    found.extend(env.cr.execute(stmt).scalars().all())
        elif not step.store:
            if real and step.keyed:
                found.extend(custom_fields.records_linking(step, model, real))
            for id_, value in cache.items():
                if type(id_) is int:
                    values = value if many else (value,)
                    if any(v in targets for v in values):
                        found.append(id_)
        return model.browse(_ordered_unique(found))

    def _mark_to_compute(
        self, field: f.Field[Any], seen: set[tuple[f.Field[Any], Any]]
    ) -> BaseModel | None:
        transaction = self.env.transaction
        protected = transaction.protected.get(field, ())
        ids = [i for i in self._ids if (field, i) not in seen and i not in protected]
        if not ids:
            return None
        seen.update((field, i) for i in ids)
        cache = transaction.cache.get(field)
        if cache:
            for id_ in ids:
                cache.pop(id_, None)
        if field.store and field.compute:
            real = [i for i in ids if type(i) is int]
            if real:
                transaction.tocompute[field].update(real)
                dirty = transaction.dirty.get(field)
                if dirty:
                    dirty.difference_update(real)
        return self.browse(ids)

    # ================================================================ create
    @api.model
    def default_get(self, fields_list: Iterable[str]) -> dict[str, Any]:
        """Default values (write format) for ``fields_list``: context ``default_<name>`` keys
        first, then the defaults users set (``sys.field_default``), then the field defaults."""
        result: dict[str, Any] = {}
        context = self.env.context
        delegated = {name for (model, _link), names in self.pool.delegated_fields.items()
                     if model == self._name for name in names}  # fmt: skip
        user_defaults = _user_defaults(self) if "sys.field_default" in self.pool else {}
        for name in fields_list:
            key = f"default_{name}"
            if key in context:
                result[name] = context[key]
                continue
            if name in user_defaults:
                result[name] = user_defaults[name]
                continue
            field = self._fields[name]
            # fields delegated through _inherits take the parent field's default
            source = field.related_field if name in delegated and field.default is None else field
            if source is not None and source.default is not None:
                result[name] = source.get_default(self)
        return result

    def create(self, vals_list: Any) -> Self:
        """Create records from a dict or a list of dicts; returns the new records.

        Overrides always receive a list of dicts (the registry normalises the argument).
        """
        if not vals_list:
            return self.browse()
        self.check_access("create")
        env = self.env
        fields = self._fields
        vals_list = [dict(vals) for vals in vals_list]
        missing: set[str] = set()
        for vals in vals_list:
            for name in vals:
                if name not in fields:
                    raise ValueError(f"invalid field {self._name}.{name}")
            missing.update(name for name in fields if name not in vals)
            self._check_field_access(vals, "write")
        custom = self.pool.custom
        if self._name in custom.computed:
            missing -= custom.computed[self._name]
        defaults = self.default_get(sorted(missing)) if missing else {}
        vals_list = [
            {**{k: v for k, v in defaults.items() if k not in vals}, **vals} for vals in vals_list
        ]
        for vals in vals_list:  # the ORM sets the magic columns itself
            for magic in MAGIC_FIELDS:
                vals.pop(magic, None)

        if self._name in custom.computed or self._name in custom.required:
            custom_fields.check_values(self, vals_list, new=True)
        delegated = self._create_parents(vals_list)
        self._precompute(vals_list)
        entered: list[dict[f.Field[Any], Any]] = []
        if self._name in custom.keyed:
            entered = custom_fields.pack(self, vals_list)

        columns = [x for x in fields.values() if x.column]
        now = f.Datetime.now()
        rows: list[dict[str, Any]] = []
        cache_rows: list[dict[f.Field[Any], Any]] = []
        for vals in vals_list:
            cached: dict[f.Field[Any], Any] = {}
            for field in columns:
                if field.name in vals:
                    value = field.convert_to_cache(vals[field.name], self)
                elif field.compute or field.name in MAGIC_FIELDS:
                    continue
                else:
                    value = field.convert_to_cache(field.implicit_default(), self, validate=False)
                if value is None and field.required and not field.compute:
                    raise ValidationError(
                        _(
                            "Field '{field}' of {value} is required.",
                            field=field.string,
                            value=self._description or self._name,
                        )
                    )
                cached[field] = value
            if self._log_access:
                for name, value in (("create_uid", env.uid), ("create_date", now),
                                    ("write_uid", env.uid), ("write_date", now)):  # fmt: skip
                    cached[fields[name]] = fields[name].convert_to_cache(
                        value, self, validate=False
                    )
            cache_rows.append(cached)
            rows.append({x.name: x.convert_to_column(value) for x, value in cached.items()})

        ids = self._insert_rows(rows)
        records = self.browse(ids)
        transaction = env.transaction

        # cache what was inserted; schedule the stored computed fields nobody gave
        for id_, cached in zip(ids, cache_rows, strict=True):
            for field, value in cached.items():
                transaction.cache[field][id_] = value
        for id_, keyed in zip(ids, entered, strict=False):
            for field, value in keyed.items():
                transaction.cache[field][id_] = value
        links = {field.name for keyed in entered for field in keyed}
        for field in fields.values():
            if field.type in ("one2many", "many2many") and field.store:
                cache = transaction.cache[field]
                for id_ in ids:
                    cache[id_] = ()
        computed: set[str] = set()
        for field in fields.values():
            if field.compute and field.store:
                todo = [
                    id_ for id_, vals in zip(ids, vals_list, strict=True) if field.name not in vals
                ]
                if todo:
                    transaction.tocompute[field].update(todo)
                    computed.add(field.name)

        given = {name for vals in vals_list for name in vals}
        if entered:  # what is in it was cached above, and is told by its own fields
            given.discard(custom_fields.COLUMN)
        column_names = {x.name for x in columns}
        explicit = {
            fields[name]: [id_ for id_, vals in zip(ids, vals_list, strict=True) if name in vals]
            for name in given if fields[name].compute and fields[name].store
        }  # fmt: skip
        with _protecting(transaction, explicit):
            records._modified((given & column_names) | computed, created=True)
            if links:
                records._modified(links, created=True)
        if self._name in self.pool.amounts:  # after what forgets the currency of a line
            records._round_amounts(given | links)
        for name in links:
            if fields[name].type == "many2one" and self.pool.inverse_one2many.get(fields[name]):
                records._update_one2many_caches(fields[name], {})
        for field in columns:
            if (
                field.type == "many2one"
                and field.name in given
                and self.pool.inverse_one2many.get(field)
            ):
                records._update_one2many_caches(field, {})

        # x2many commands and inverse methods, grouped per field
        for name in sorted(given - column_names):
            field = fields[name]
            if field.type in ("one2many", "many2many") and field.store:
                per_record = [
                    (record, vals[name])
                    for record, vals in zip(records, vals_list, strict=True)
                    if name in vals
                ]
                self._write_x2many(field, per_record)
        records._apply_inverses(dict.fromkeys(given - column_names), vals_list)
        for link, parent_vals in delegated:  # values for parents given by link
            for record, extra in zip(records, parent_vals, strict=True):
                if extra:
                    record[link].write(extra)

        records.check_access("create")
        records._validate_constraints(given | computed)
        if self._name in self.pool.event_interest:
            events.record_create(records)
        if self.env.transaction.trace is not None:
            self.env.transaction.trace.append(("create", self._name, records._ids))
        if self._name in self.pool.followed:
            events.record_change(records)
        return records

    def _insert_rows(self, rows: list[dict[str, Any]]) -> list[int]:
        table = self._sa_table
        ids: list[int] = []
        with self._sql_errors():
            if all(rows):
                by_columns: dict[tuple[str, ...], list[int]] = defaultdict(list)
                for index, row in enumerate(rows):
                    by_columns[tuple(sorted(row))].append(index)
                result: dict[int, int] = {}
                for indexes in by_columns.values():
                    # one statement per page of rows (unnest arrays on PostgreSQL)
                    inserted = insert_returning_ids(self.env.cr, table, [rows[i] for i in indexes])
                    result.update(zip(indexes, inserted, strict=True))
                ids = [result[i] for i in range(len(rows))]
            else:
                for row in rows:
                    stmt = sa.insert(table).values(row).returning(table.c.id)
                    ids.append(self.env.cr.execute(stmt).scalar_one())
        return ids

    def _create_parents(
        self, vals_list: list[dict[str, Any]]
    ) -> list[tuple[str, list[dict[str, Any]]]]:
        """For ``_inherits``: create the parent records and move their values out of vals."""
        result: list[tuple[str, list[dict[str, Any]]]] = []
        for parent_model, link in self._inherits.items():
            parent_fields = self.pool.delegated_fields.get((self._name, link), set())
            to_create: list[dict[str, Any]] = []
            positions: list[int] = []
            later: list[dict[str, Any]] = []
            for index, vals in enumerate(vals_list):
                parent_vals = {name: vals.pop(name) for name in list(vals) if name in parent_fields}
                if vals.get(link):
                    later.append(parent_vals)
                else:
                    to_create.append(parent_vals)
                    positions.append(index)
                    later.append({})
            if to_create:
                parents = self.env[parent_model].create(to_create)
                for index, parent_id in zip(positions, parents._ids, strict=True):
                    vals_list[index][link] = parent_id
            result.append((link, later))
        return result

    def _precompute(self, vals_list: list[dict[str, Any]]) -> None:
        """Compute ``precompute=True`` fields on in-memory records before the INSERT."""
        fields = [x for x in self._fields.values() if x.precompute]
        if not fields:
            return
        for vals in vals_list:
            todo = [x for x in fields if x.name not in vals]
            if not todo:
                continue
            record = self.new(vals)
            for field in todo:
                vals[field.name] = field.convert_to_write(record[field.name], record)

    @api.readonly
    def find_duplicates(self) -> dict[int, dict[int, list[str]]]:
        """Records that duplicate these by the model's ``_duplicate_keys``: ``{id: {duplicate
        id: [matching fields]}}``, one query per key for the whole recordset."""
        self.check_access("read")
        return duplicates.find_duplicates(self)

    @api.private
    def _merge_prepare(
        self, model_name: str, field_name: str, target_id: int, source_ids: list[int]
    ) -> None:
        """Called before merging records ``source_ids`` of ``model_name`` into ``target_id``
        repoints this model's ``field_name`` (a Many2one, or ``res_id`` of ``res_model``/
        ``res_id`` pairs): drop the rows that would then break a unique constraint
        (``mail.follower`` does)."""

    @api.private
    def _personal_texts(self) -> list[str]:
        """Texts of these records that other models may have copied (names, email addresses,
        phone numbers): erasing the records replaces them where models look for them."""
        return []

    @api.private
    def _erase_personal_data(self) -> None:
        """Anonymise these records in place (models with ``_personal_data = True``)."""
        raise NotImplementedError(f"{self._name} does not say how to erase its records")

    @api.private
    def _erase_references(self, model_name: str, ids: list[int], texts: list[str]) -> None:
        """Called on every model when records ``ids`` of ``model_name`` are erased: remove
        this model's copies of ``texts`` and rows that only describe those records."""

    @api.private
    def _export_references(self, model_name: str, ids: list[int]) -> list[dict[str, Any]]:
        """Called on every model when the personal data of records ``ids`` of ``model_name`` is
        exported: rows about them that no reference points out, as ``{"model", "description",
        "field", "records": [[id, text]]}``."""
        return []

    @api.private
    def ai_extract(
        self, schema: Any, sources: Any = None, instructions: str | None = None,
        batch_size: int = 25,
    ) -> dict[int, dict[str, Any] | None]:  # fmt: skip
        """Ask the assistant for values about each of these records (the ``ai`` addon).

        ``schema`` describes one record's answer (a JSON Schema object, or a
        :class:`msgspec.Struct` type); ``sources`` are the fields it reads (with the current
        user's rights; fields marked ``ai=False`` are refused). Records go to the model in
        batches of ``batch_size``, each call within the budgets and recorded as an ``ai.run``.
        Returns the checked answer of each record, or ``None`` when the model gave none that
        matches the schema. Raises :class:`UserError` when a budget is used up or the model
        fails before any answer came back.
        """
        if "ai.extract" not in self.env.registry:
            raise UserError(_("Install the AI app to ask the assistant."))
        result = self.env["ai.extract"]._run(self, schema, sources, instructions=instructions,
                                             batch_size=batch_size)  # fmt: skip
        if result.stopped and not result.values:
            raise UserError(result.stopped)
        return {record_id: result.values.get(record_id) for record_id in self.ids}

    @api.private
    def _compute_custom_fields(self) -> None:
        """Compute method of every custom field (:mod:`modora.orm.custom_fields`)."""
        custom_fields.compute(self)

    @api.private
    def _inverse_custom_fields(self) -> None:
        """Tells that custom fields can be written (``custom_fields.store`` does it)."""

    def _apply_inverses(
        self, names: Mapping[str, Any], vals_list: list[dict[str, Any]] | None = None
    ) -> None:
        """Set non-stored fields with an inverse in cache, then run their inverse methods."""
        fields = [
            self._fields[n] for n in names
            if not self._fields[n].store and self._fields[n].inverse and not self._fields[n].keyed
        ]  # fmt: skip
        if not fields:
            return
        transaction = self.env.transaction
        done: set[Any] = set()
        for field in fields:
            for index, record in enumerate(self):
                vals = vals_list[index] if vals_list is not None else names
                if field.name in vals:
                    transaction.cache[field][record._ids[0]] = field.convert_to_cache(
                        vals[field.name], record
                    )
        for field in fields:
            key = field.inverse if isinstance(field.inverse, str) else field
            if key in done:
                continue
            done.add(key)
            # fields sharing an inverse method run it once, on every record setting one
            names_ = {x.name for x in fields if x is field or x.inverse == key}
            targets = (
                self
                if vals_list is None
                else self.browse(
                    [r._ids[0] for r, v in zip(self, vals_list, strict=True) if names_ & set(v)]
                )
            )
            field.determine_inverse(targets)

    # ================================================================ write
    def write(self, vals: Mapping[str, Any]) -> bool:
        """Write ``vals`` on every record of ``self``. Values are flushed in batches later."""
        if not self._ids:
            return True
        if any(type(i) is not int for i in self._ids):
            raise ValueError("write() on in-memory records; assign fields instead")
        vals = dict(vals)
        fields = self._fields
        for name in vals:
            if name not in fields:
                raise ValueError(f"invalid field {self._name}.{name}")
        self.check_access("write")
        self._check_field_access(vals, "write")
        env = self.env
        transaction = env.transaction
        custom = self.pool.custom
        if self._name in custom.computed or self._name in custom.required:
            custom_fields.check_values(self, [vals], new=False)
        for magic in MAGIC_FIELDS:
            vals.pop(magic, None)
        if self._log_access:
            vals["write_uid"] = env.uid
            # to the microsecond: two changes within a second are two versions (see save())
            vals["write_date"] = datetime.now(UTC).replace(tzinfo=None)

        tracked = [fields[name] for name in vals if fields[name].tracking]
        if tracked:
            self._track_capture(tracked)

        # before: old Many2one values, to fix the One2many caches of former parents
        old_parents: dict[f.Field[Any], dict[Any, Any]] = {}
        for name in vals:
            field = fields[name]
            if field.type == "many2one" and field.store and self.pool.inverse_one2many.get(field):
                for record in self:
                    field.__get__(record)
                cache = transaction.cache[field]
                old_parents[field] = {id_: cache.get(id_) for id_ in self._ids}

        ids = self._ids
        for name, value in vals.items():
            field = fields[name]
            if not field.column:
                continue
            if field.translate and not isinstance(value, dict | None) and value is not False:
                # one language changes: merge into each record's texts
                cache = transaction.cache[field]
                missing = [id_ for id_ in ids if id_ not in cache]
                if missing:
                    self.sudo().browse(missing)._fetch_field(field)
                for id_ in ids:
                    cache[id_] = field.merge_translation(cache.get(id_), value, env.lang)  # type: ignore[attr-defined]
                transaction.dirty[field].update(ids)
                continue
            if field.per_company and not isinstance(value, dict):
                # the current company's value changes: merge into each record's values
                cache = transaction.cache[field]
                missing = [id_ for id_ in ids if id_ not in cache]
                if missing:
                    self.sudo().browse(missing)._fetch_field(field)
                for id_ in ids:
                    cache[id_] = field.merge_company(cache.get(id_), value, self)
                transaction.dirty[field].update(ids)
                continue
            cached = field.convert_to_cache(value, self)
            if cached is None and field.required and not field.compute:
                raise ValidationError(
                    _(
                        "Field '{field}' of {value} is required.",
                        field=field.string,
                        value=self._description or self._name,
                    )
                )
            cache = transaction.cache[field]
            for id_ in ids:
                cache[id_] = cached
            transaction.dirty[field].update(ids)
            if field.compute:
                pending = transaction.tocompute.get(field)
                if pending:
                    pending.difference_update(ids)
        if self._name in self.pool.amounts:
            self._round_amounts(vals)

        for name in vals:
            field = fields[name]
            if field.type in ("one2many", "many2many") and field.store:
                self._write_x2many(field, [(record, vals[name]) for record in self])
        if self._name in custom.keyed and (
            keyed := {n: vals[n] for n in vals if fields[n].keyed and not fields[n].store}
        ):
            custom_fields.store(self, keyed)
        self._apply_inverses({n: vals[n] for n in vals if not fields[n].store})

        explicit = {fields[n]: list(ids) for n in vals if fields[n].compute and fields[n].store}
        with _protecting(transaction, explicit):
            self._modified([n for n in vals if fields[n].column or fields[n].compute])
        for field, before in old_parents.items():
            self._update_one2many_caches(field, before)
        self._validate_constraints(set(vals))
        if self._name in self.pool.event_interest:
            events.record_write(self, vals)
        if self.env.transaction.trace is not None:
            self.env.transaction.trace.append(("write", self._name, self._ids))
        if self._name in self.pool.followed:
            events.record_change(self)
        return True

    def _write_each(self, vals_list: Sequence[Mapping[str, Any]]) -> None:
        """Write to each record the values it has at the same place of ``vals_list``: what a
        method worked out for all of them at once, like the prices of the lines of an order.

        Unlike a ``write`` per record, access is checked, dependents are found and constraints
        run once. The ``write`` methods of the models are not called, and values that are there
        already are left out. For stored fields (no texts in several languages, no values per
        company, no One2many); records in memory take their values like drafts.
        """
        rows = list(zip(self, vals_list, strict=True))
        if any(type(i) is not int for i in self._ids):
            for record, vals in rows:
                record._update_new_records(vals)
            return
        names = list(dict.fromkeys(name for _record, vals in rows for name in vals))
        if not names:
            return
        fields = [self._fields[name] for name in names]
        for field in fields:
            plain = field.column and not (field.translate or field.per_company or field.keyed)
            if not (plain or (field.type == "many2many" and field.store)):
                raise ValueError(f"{field} cannot be written record by record")
        self.check_access("write")
        self._check_field_access(names, "write")
        transaction = self.env.transaction
        known = self.sudo()
        tracked = [field for field in fields if field.tracking]
        if tracked:
            self._track_capture(tracked)
        changed: dict[f.Field[Any], list[int]] = {}
        before: dict[f.Field[Any], dict[Any, Any]] = {}
        for field in fields:
            for record in known:  # one query for all of them
                field.__get__(record)
            cache = transaction.cache[field]
            own = [(record, vals[field.name]) for record, vals in rows if field.name in vals]
            if not field.column:
                self._write_x2many(field, own)
                continue
            before[field] = {id_: cache.get(id_) for id_ in self._ids}
            for record, value in own:
                converted = field.convert_to_cache(value, self)
                if converted != cache.get(record.id):
                    cache[record.id] = converted
                    changed.setdefault(field, []).append(record.id)
        if self._log_access and changed:
            ids = list(dict.fromkeys(i for some in changed.values() for i in some))
            stamp = {"write_uid": self.env.uid,
                     "write_date": datetime.now(UTC).replace(tzinfo=None)}  # fmt: skip
            for name, value in stamp.items():
                field = self._fields[name]
                transaction.cache[field].update(dict.fromkeys(ids, value))
                transaction.dirty[field].update(ids)
        for field, ids in changed.items():
            transaction.dirty[field].update(ids)
            if field.compute and (pending := transaction.tocompute.get(field)):
                pending.difference_update(ids)
        if self._name in self.pool.amounts:
            self._round_amounts([field.name for field in changed])
        with _protecting(transaction, {x: ids for x, ids in changed.items() if x.compute}):
            for ids in {tuple(ids): None for ids in changed.values()}:
                self.browse(ids)._modified([x.name for x, own in changed.items()
                                            if tuple(own) == ids])  # fmt: skip
        for field, ids in changed.items():
            if field.type == "many2one" and self.pool.inverse_one2many.get(field):
                self.browse(ids)._update_one2many_caches(field, before[field])
        self._validate_constraints(set(names))
        if changed:
            touched = self.browse(dict.fromkeys(i for ids in changed.values() for i in ids))
            if self._name in self.pool.event_interest:
                events.record_write(touched, [field.name for field in changed])
            if self._name in self.pool.followed:
                events.record_change(touched)

    def _round_amounts(self, names: Collection[str]) -> None:
        """Round the amounts among ``names``, just put in the cache, to each record's currency;
        when ``names`` holds a currency field, also the amounts entered in that currency."""
        transaction = self.env.transaction
        for currency_name, amounts in self.pool.amounts[self._name].items():
            changed = currency_name in names
            todo = [
                x for x in amounts if x.name in names
                or (changed and ((x.column and not x.compute) or (x.keyed and x.formula is None)))
            ]  # fmt: skip
            if not todo:
                continue
            records = self.sudo()
            company = f.company_key(self.env) if any(x.per_company for x in todo) else ""
            found: dict[Any, list[tuple[f.Field[Any], Any, float]]] = {}
            for field in todo:
                cache = transaction.cache[field]
                currency_field = self.pool.amount_currency.get(field)
                if field.name not in names:
                    missing = [i for i in self._ids if type(i) is int and i not in cache]
                    if missing and field.keyed:
                        custom_fields.compute(records.browse(missing))
                    elif missing:
                        records.browse(missing)._fetch_field(field)
                for id_ in self._ids:
                    value = cache.get(id_)
                    if field.per_company and value:
                        value = value.get(company)
                    if value and not (
                        currency_field and transaction.rounded(currency_field, id_, value) == value
                    ):
                        found.setdefault(id_, []).append((field, id_, value))
            by_currency: dict[Any, list[tuple[f.Field[Any], Any, float]]] = {}
            # the batch these come from: the currency of a line is often that of its order
            for record in records.browse(found).with_prefetch(self._prefetch_ids):
                currency = record[currency_name]
                if currency:
                    by_currency.setdefault(currency, []).extend(found[record._ids[0]])
            for currency, items in by_currency.items():
                rounded = currency._round_amounts([value for _field, _id, value in items])
                transaction.places[currency.id] = currency._amount_places()
                for (field, id_, before), value in zip(items, rounded, strict=True):
                    if value == before:
                        continue
                    cache = transaction.cache[field]
                    cache[id_] = {**cache[id_], company: value} if field.per_company else value
                    if type(id_) is int and field.column:
                        transaction.dirty[field].add(id_)
                    elif type(id_) is int and field.keyed and field.formula is None:
                        custom_fields.keep(records.browse(id_), [field])

    def _track_capture(self, tracked: Sequence[f.Field[Any]]) -> None:
        """Keep the values of ``tracked`` fields before a write: the first value since the last
        flush wins, so a flush logs one change per field from its first to its last value."""
        transaction = self.env.transaction
        pending = transaction.tracking.setdefault(self._name, {})
        uid = self.env.uid
        todo = [
            id_ for id_ in self._ids
            if id_ not in pending or any(x.name not in pending[id_][1] for x in tracked)
        ]  # fmt: skip
        if not todo:
            return
        records = self.sudo().browse(todo)
        for field in tracked:
            cache = transaction.cache[field]
            for record in records:
                id_ = record._ids[0]
                old = pending.setdefault(id_, (uid, {}))[1]
                if field.name not in old:
                    field.__get__(record)  # loads the whole batch on the first miss
                    old[field.name] = cache.get(id_)

    @api.private
    def _track_changes(self, changes: dict[int, tuple[int, dict[str, Any]]]) -> None:
        """Log changes of ``tracking=True`` fields, called at flush with
        ``{record id: (user id, {field name: value before, in cache format})}`` for the records
        written since the last flush; the current values are the new ones. Does nothing here:
        ``mail.thread`` logs them on the records' threads."""

    def _update_one2many_caches(
        self, field: f.Field[Any], before: Mapping[Any, Any], after: Mapping[Any, Any] | None = None
    ) -> None:
        """After the Many2one ``field`` of ``self`` changed from ``before`` to ``after`` (default:
        the cached values), fix the inverse One2many caches."""
        transaction = self.env.transaction
        current = transaction.cache[field] if after is None else after
        for o2m in self.pool.inverse_one2many.get(field, ()):
            parents: set[Any] = set()
            cache = transaction.cache[o2m]
            for id_ in self._ids:
                old, new = before.get(id_), current.get(id_)
                if old == new:
                    continue
                for parent, add in ((old, False), (new, True)):
                    if parent is None or (type(parent) is int and type(id_) is not int):
                        continue  # an in-memory child never shows up on a real parent
                    parents.add(parent)
                    if parent not in cache:
                        continue
                    if o2m.domain and type(parent) is int:
                        del cache[parent]  # the child may not match: read again when needed
                    elif add:
                        if id_ not in cache[parent]:
                            cache[parent] = (*cache[parent], id_)
                    else:
                        cache[parent] = tuple(i for i in cache[parent] if i != id_)
            if parents:
                parent_model = transaction.root_env[o2m.model_name]
                parent_model.browse(parents)._modified([o2m.name])

    def _write_x2many(
        self, field: f.Field[Any], per_record: Sequence[tuple[BaseModel, Any]]
    ) -> None:
        """Apply x2many commands; One2many creates are batched in one ``create`` call."""
        comodel = self.env[field.comodel_name]
        if field.type == "one2many":
            inverse = field.inverse_name
            inverse_field = comodel._fields[inverse]
            creates: list[dict[str, Any]] = []
            for record, value in per_record:
                for op, rid, payload in normalize_commands(value):
                    if op == "create":
                        creates.append({**payload, inverse: record.id})
                    elif op == "update":
                        comodel.browse(rid).write(payload)
                    elif op == "delete":
                        comodel.browse(rid).unlink()
                    elif op == "link":
                        comodel.browse(rid).write({inverse: record.id})
                    elif op in ("unlink", "clear", "set"):
                        current = field.__get__(record)
                        if op == "unlink":
                            drop = current & comodel.browse(rid)
                        elif op == "clear":
                            drop = current
                        else:
                            keep = comodel.browse(payload)
                            drop = current - keep
                            (keep - current).write({inverse: record.id})
                        if drop:
                            if inverse_field.required:
                                drop.unlink()
                            else:
                                drop.write({inverse: None})
            if creates:
                comodel.create(creates)
            return

        # many2many: relation rows are written right away
        rel = self.pool.relation_tables[field.relation]
        col1, col2 = field.column1, field.column2
        cache = self.env.transaction.cache[field]
        to_add: list[tuple[int, int]] = []
        to_remove: list[tuple[int, int]] = []
        touched_targets: set[int] = set()
        pending_creates: list[tuple[int, dict[str, Any]]] = []
        for record, value in per_record:
            current = list(field.__get__(record)._ids)
            for op, rid, payload in normalize_commands(value):
                if op == "create":
                    pending_creates.append((record.id, payload))
                elif op == "update":
                    comodel.browse(rid).write(payload)
                elif op == "delete":
                    if rid in current:
                        current.remove(rid)
                    comodel.browse(rid).unlink()
                elif op == "unlink":
                    if rid in current:
                        current.remove(rid)
                        to_remove.append((record.id, rid))
                elif op == "link":
                    if rid not in current:
                        current.append(rid)
                        to_add.append((record.id, rid))
                elif op == "clear":
                    to_remove.extend((record.id, rid) for rid in current)
                    current = []
                elif op == "set":
                    wanted = list(dict.fromkeys(payload))
                    to_remove.extend((record.id, rid) for rid in current if rid not in wanted)
                    to_add.extend((record.id, rid) for rid in wanted if rid not in current)
                    current = wanted
            cache[record.id] = tuple(current)
        if pending_creates:
            created = comodel.create([payload for _id, payload in pending_creates])
            for (source, _payload), target in zip(pending_creates, created._ids, strict=True):
                to_add.append((source, target))
                cache[source] = (*cache.get(source, ()), target)
        cr = self.env.cr
        if to_remove:
            stmt = sa.delete(rel).where(
                rel.c[col1] == sa.bindparam("a"), rel.c[col2] == sa.bindparam("b")
            )
            cr.execute(stmt, [{"a": a, "b": b} for a, b in to_remove])
        if to_add:
            unique = list(dict.fromkeys(to_add))
            with self._sql_errors():
                cr.execute(sa.insert(rel), [{col1: a, col2: b} for a, b in unique])
        touched_targets.update(b for _a, b in to_add + to_remove)
        sources = {a for a, _b in to_add + to_remove}
        if to_add:  # keep the comodel order: read again when needed
            self.env.transaction.invalidate([field], {a for a, _b in to_add})
        if sources:
            self.browse(sources)._modified([field.name])
        for other in self.pool.many2many_inverses.get(field, ()):
            self.env.transaction.invalidate([other], touched_targets)
            if touched_targets:
                comodel.browse(touched_targets)._modified([other.name])

    # ================================================================ unlink
    def unlink(self) -> bool:
        """Delete the records (and, through foreign keys, cascade or nullify references)."""
        if not self._ids:
            return True
        self.check_access("unlink")
        env = self.env
        if self._audit and "sys.audit" in env.registry:
            env["sys.audit"]._log_deletion(self)
        if self._name in self.pool.event_interest:
            events.record_unlink(self)
        if env.transaction.trace is not None:
            env.transaction.trace.append(("unlink", self._name, self._ids))
        if self._name in self.pool.followed:
            events.record_change(self)
        transaction = env.transaction
        fields = self._fields
        env.flush_all()
        # dependents of these records must be recomputed, once the records are gone: nothing
        # between here and the deletion may flush; o2m caches of parents fixed
        self._modified([name for name, field in fields.items() if field.column or field.compute])
        for field in fields.values():
            if field.type == "many2one" and field.store and self.pool.inverse_one2many.get(field):
                for record in self:
                    field.__get__(record)
                cache = transaction.cache[field]
                before = {id_: cache.get(id_) for id_ in self._ids}
                self._update_one2many_caches(field, before, dict.fromkeys(self._ids))
        # the records themselves need no recomputation
        ids = set(self._ids)
        for field in fields.values():
            pending = transaction.tocompute.get(field)
            if pending:
                pending.difference_update(ids)
        table = self._sa_table
        with self._sql_errors():
            for chunk in itertools.batched(self._ids, 10_000, strict=False):
                env.cr.execute(sa.delete(table).where(in_ids(table.c.id, chunk)))
        for field in fields.values():
            transaction.invalidate([field], ids)
            pending = transaction.tocompute.get(field)
            if pending:
                pending.difference_update(ids)
        # references to the deleted records: drop stale cached values
        for field in self.pool.fields_referencing.get(self._name, ()):
            transaction.invalidate([field])
        for name in self._cascading():  # what the database deleted with them is not computed
            dependent = env[name]
            for other in dependent._fields.values():
                pending = transaction.tocompute.get(other)
                if pending:
                    pending.intersection_update(dependent.browse(pending).exists()._ids)
        # values of Binary(attachment=True) fields go with their records
        stored_in_attachments = [
            name for name, field in fields.items() if getattr(field, "attachment", False)
        ]
        if stored_in_attachments:
            env(su=True)["sys.attachment"].search(
                [("res_model", "=", self._name), ("res_field", "in", stored_in_attachments),
                 ("res_id", "in", list(ids))]
            ).unlink()  # fmt: skip
        return True

    def _cascading(self) -> list[str]:
        """The models whose records the database deletes with records of this one, and with
        those in turn."""
        found: list[str] = []
        todo = [self._name]
        while todo:
            fields = self.pool.fields_referencing.get(todo.pop(), ())
            models = {field.model_name for field in fields
                      if field.type == "many2one" and field.store and field.ondelete == "cascade"}  # fmt: skip
            new = sorted(models.difference(found))
            found += new
            todo += new
        return found

    # ================================================================ read
    def _readable_fields(self) -> list[str]:
        return [
            name for name, field in self._fields.items()
            if not field.private and (not field.groups or self._user_in_groups(field.groups))
        ]  # fmt: skip

    def _columns_behind(self, names: Iterable[str]) -> list[str]:
        """The columns that the computed fields among ``names`` which are not stored read
        (``display_name``: ``name``), besides ``names``: loading them with the others saves a
        query."""
        found: dict[str, None] = {}
        for name in names:
            field = self._fields[name]
            if field.keyed:
                found[custom_fields.COLUMN] = None
                continue
            if field.store or not field.compute:
                continue
            for path in field.depends:
                head = self._fields.get(path.split(".", 1)[0])
                if head is not None and head.column and head.prefetch and head.name != "id":
                    found[head.name] = None
        return [name for name in found if name not in names]

    @api.readonly
    def read(self, fields: Sequence[str] | None = None) -> list[dict[str, Any]]:
        """Values of ``fields`` (all readable fields if None) as a list of dicts.

        Many2one values are ids, x2many values are lists of ids.
        """
        names = list(fields) if fields else self._readable_fields()
        for name in names:
            if name not in self._fields:
                raise ValueError(f"invalid field {self._name}.{name}")
        if not self._access_info("read")[0]:
            self.check_access("read")  # says why
        self._check_field_access(names, "read")
        stored = [self._fields[n] for n in names if self._fields[n].store and n != "id"]
        stored += [self._fields[n] for n in self._columns_behind(names)]
        if stored:  # fetch only what the cache lacks (search_read has just cached the rows)
            caches = self.env.transaction.cache
            real = [i for i in self._ids if type(i) is int]
            missing: dict[int, None] = {}
            lacking = []  # (a search has cached the columns, not the tags)
            for field in stored:
                cache = caches.get(field) or {}
                without = [i for i in real if i not in cache]
                if without:
                    lacking.append(field)
                    missing.update(dict.fromkeys(without))
            if missing:
                self.browse(i for i in real if i in missing)._fetch_fields(lacking)
        self.check_access("read")  # of those the queries above did not find under the rule
        result = []
        for record in self:
            row: dict[str, Any] = {"id": record._ids[0]}
            for name in names:
                if name == "id":
                    continue
                field = self._fields[name]
                row[name] = field.convert_to_read(field.__get__(record), record)
            result.append(row)
        return result

    # ================================================================ search
    def _search_node(self, domain: Any, operation: str = "read") -> Node:
        """The domain with the active filter and the record rules applied."""
        node = parse(domain)
        if not self.env.su:
            self._check_domain_access(node)
        if "active" in self._fields and self.env.context.get("active_test", True):
            mentioned = {path.split(".", 1)[0] for path in paths_in(node)}
            if "active" not in mentioned:
                node = And((node, parse([("active", "=", True)])))
        _allowed, rule = self._access_info(operation)
        if rule is not None:
            node = And((node, rule))
        return normalize(node)

    @api.readonly
    def search(
        self,
        domain: Any = None,
        offset: int = 0,
        limit: int | None = None,
        order: str | None = None,
    ) -> Self:
        """Records matching ``domain``, ordered by ``order`` (default: the model order)."""
        self.check_access("read")
        self.env.flush_all()
        query = Query(self)
        cr = self.env.cr
        if limit is None and not offset and cr.dialect == "postgresql":
            # every match: one row holding the ids as an array, in order
            stmt = query.select_id_array(self._search_node(domain), order)
            ids = tuple(cr.execute(stmt).scalar() or ())
        else:
            stmt = query.select([query.table.c.id], self._search_node(domain), order, limit, offset)
            ids = tuple(cr.fetch_column(stmt))
        return self._browse(self.env, ids, ids)

    @api.readonly
    def search_count(self, domain: Any = None, limit: int | None = None) -> int:
        """Number of records matching ``domain``."""
        self.check_access("read")
        self.env.flush_all()
        query = Query(self)
        if limit is not None:
            inner = query.select(
                [query.table.c.id], self._search_node(domain), False, limit
            ).subquery()
            stmt = sa.select(sa.func.count()).select_from(inner)
        else:
            stmt = query.select([sa.func.count()], self._search_node(domain), order=False)
        return self.env.cr.execute(stmt).scalar_one()

    @api.readonly
    def search_fetch(
        self,
        domain: Any,
        field_names: Sequence[str],
        offset: int = 0,
        limit: int | None = None,
        order: str | bool | None = None,
    ) -> Self:
        """Like :meth:`search`, and load ``field_names`` into the cache in the same query;
        ``order=False`` leaves the order to the database."""
        self.check_access("read")
        self._check_field_access(field_names, "read")
        self.env.flush_all()
        columns = [self._fields[n] for n in field_names if self._fields[n].column]
        columns += [self._fields[n] for n in self._columns_behind(field_names)]
        query = Query(self)
        selected = [query.table.c.id, *(query.table.c[x.name] for x in columns)]
        stmt = query.select(selected, self._search_node(domain), order, limit, offset)
        records = self._from_rows(columns, self.env.cr.execute(stmt).all())
        ids = records._ids
        others = [
            self._fields[n]
            for n in field_names
            if not self._fields[n].column and self._fields[n].store and n != "id"
        ]
        if others and ids:
            records._fetch_fields(others)
        return records

    def _from_rows(self, columns: Sequence[f.Field[Any]], rows: Iterable[Sequence[Any]]) -> Self:
        """The records of ``rows``, each an id and the values of ``columns``, which are cached."""
        cache = self.env.transaction.cache
        caches = [cache[x] for x in columns]
        ids = []
        for row in rows:
            id_ = row[0]
            ids.append(id_)
            for field, values, value in zip(columns, caches, row[1:], strict=True):
                if id_ not in values:
                    values[id_] = field.convert_from_column(value)
        self._mark_seen(ids)
        return self._browse(self.env, tuple(ids), tuple(ids))

    @api.readonly
    def search_read(
        self,
        domain: Any = None,
        fields: Sequence[str] | None = None,
        offset: int = 0,
        limit: int | None = None,
        order: str | None = None,
    ) -> list[dict[str, Any]]:
        """:meth:`search` followed by :meth:`read`, fetching stored columns in the same query."""
        names = list(fields) if fields else self._readable_fields()
        records = self.search_fetch(
            domain, [n for n in names if n in self._fields], offset, limit, order
        )
        return records.read(names)

    @api.readonly
    def read_group(
        self,
        domain: Any,
        groupby: Sequence[str],
        aggregates: Sequence[str] = ("__count",),
        order: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """Aggregate the records matching ``domain`` by ``groupby``.

        ``groupby`` items are stored field names, with ``:day|week|month|quarter|year`` for
        dates; the periods of a datetime are those of the user's time zone (``env.zone``).
        ``aggregates`` items are ``"__count"`` or ``"field:function"`` with function in
        sum, avg, min, max, count, count_distinct, bool_and, bool_or. Each result row maps
        every groupby and aggregate spec to its value (Many2one groups give ids).
        """
        self.check_access("read")
        self._check_field_access(
            [spec.partition(":")[0] for spec in (*groupby, *aggregates) if spec != "__count"],
            "group by",
        )
        self.env.flush_all()
        query = Query(self)
        node = self._search_node(domain)
        where = query.where(node)
        table = query.table
        group_exprs: list[tuple[str, Any, f.Field[Any], str | None]] = []
        for spec in groupby:
            name, _, granularity = spec.partition(":")
            field = self._fields.get(name)
            if field is None or not (field.column or field.keyed):
                raise ValueError(f"cannot group by {spec!r}: not a stored column of {self._name}")
            column = _field_sql(self, field, table)
            if granularity:
                if field.type not in ("date", "datetime"):
                    raise ValueError(f"granularity {granularity!r} needs a date field, got {field}")
                if field.keyed and self.env.cr.dialect == "postgresql":
                    # custom dates are ISO text
                    column = sa.cast(column, sa.Date if field.type == "date" else sa.DateTime)
                if field.type == "datetime" and (zone := self._sql_zone()):
                    column = local_time(zone, column)
                column = date_trunc(granularity, column)
            group_exprs.append(
                (spec, column.label(f"g{len(group_exprs)}"), field, granularity or None)
            )
        agg_exprs = [
            (spec, self._aggregate_expression(table, spec).label(f"a{i}"))
            for i, spec in enumerate(aggregates)
        ]
        stmt = sa.select(*(g[1] for g in group_exprs), *(a[1] for a in agg_exprs)).select_from(
            query.from_clause()
        )
        stmt = stmt.where(where)
        if group_exprs:
            stmt = stmt.group_by(*(g[1] for g in group_exprs))
        labels = {spec: expr for spec, expr, *_ in group_exprs} | dict(agg_exprs)
        if order:
            terms = []
            for part in order.split(","):
                tokens = part.split()
                if not tokens:
                    continue
                spec, direction = tokens[0], (tokens[1].lower() if len(tokens) > 1 else "asc")
                if spec not in labels or direction not in ("asc", "desc"):
                    raise ValueError(f"invalid read_group order {part!r}")
                terms.append(Query._direction(labels[spec], direction == "desc", None))
            stmt = stmt.order_by(*terms)
        elif group_exprs:
            stmt = stmt.order_by(*(Query._direction(g[1], False, None) for g in group_exprs))
        if limit is not None:
            stmt = stmt.limit(limit)
        if offset:
            stmt = stmt.offset(offset)
        result = []
        for row in self.env.cr.execute(stmt).all():
            values: dict[str, Any] = {}
            for index, (spec, _expr, field, granularity) in enumerate(group_exprs):
                value = row[index]
                if granularity:
                    value = _as_date(value)
                elif field.per_company or field.keyed:
                    value = field.value_from_column(value)
                elif field.type != "many2one":
                    value = field.convert_from_column(value)
                values[spec] = value
            offset_ = len(group_exprs)
            for index, (spec, _expr) in enumerate(agg_exprs):
                value = row[offset_ + index]
                if spec.endswith((":bool_and", ":bool_or")) and value is not None:
                    value = bool(value)
                values[spec] = value
            result.append(values)
        return result

    def _sql_zone(self) -> str | None:
        """The user's time zone for :class:`~modora.db.functions.local_time`, ``None`` for UTC
        (and for one that the database does not know)."""
        name = self.env.zone.key
        return None if name == "UTC" or not self.env.cr.knows_zone(name) else name

    def _aggregate_expression(self, table: sa.FromClause, spec: str) -> Any:
        """The SQL of an aggregate (``"__count"`` or ``"field:function"``) over ``table``."""
        if spec == "__count":
            return sa.func.count()
        name, _, function = spec.partition(":")
        field = self._fields.get(name)
        if (
            field is None
            or (not (field.column or field.keyed) and name != "id")
            or function not in _AGGREGATES
        ):
            raise ValueError(f"invalid aggregate {spec!r}")
        column = table.c[name] if name == "id" else _field_sql(self, field, table)
        if function == "count_distinct":
            return sa.func.count(sa.distinct(column))
        if function in ("bool_and", "bool_or"):
            return (sa.func.min if function == "bool_and" else sa.func.max)(
                sa.cast(column, sa.Integer)
            )
        if function == "avg":  # a float on both databases: PostgreSQL gives a Decimal
            return sa.type_coerce(sa.func.avg(column), sa.Numeric(asdecimal=False))
        return getattr(sa.func, function)(column)

    @api.private
    def _aggregate_periods(
        self, domain: Any, aggregate: str, date: str, periods: Mapping[str, Sequence[str]]
    ) -> dict[str, Any]:
        """``{name: value}``: an aggregate of the records of ``domain`` whose ``date`` falls
        in each of the ``periods`` (``{name: (from, until)}``), read in one pass."""
        field = self._fields.get(date)
        if field is None or field.type not in ("date", "datetime") or not field.column:
            raise ValueError(f"{date!r} is not a stored date field of {self._name}")
        self.check_access("read")
        names = [date, *([aggregate.partition(":")[0]] if aggregate != "__count" else [])]
        self._check_field_access(names, "aggregate")
        self.env.flush_all()
        query = Query(self)
        column = query.table.c[date]
        value = self._aggregate_expression(query.table, aggregate)

        def day(value: Any) -> Any:
            return query._convert(self, field, value)

        bounds = {name: (day(start), day(end)) for name, (start, end) in periods.items()}
        whole = And((
            self._search_node(domain),
            Cond(date, ">=", min(start for start, _end in periods.values())),
            Cond(date, "<", max(end for _start, end in periods.values())),
        ))  # fmt: skip
        where = query.where(whole)
        stmt = sa.select(*(
            sa.funcfilter(value, sa.and_(column >= start, column < end)).label(f"p{i}")
            for i, (start, end) in enumerate(bounds.values())
        )).select_from(query.from_clause()).where(where)  # fmt: skip
        row = self.env.cr.execute(stmt).one()
        return dict(zip(periods, row, strict=True))

    @api.private
    def _count_each(self, domains: Sequence[Any]) -> list[int]:
        """How many records each of ``domains`` finds (what :meth:`search_count` gives for
        them), in one query."""
        self.check_access("read")
        if not domains:
            return []
        self.env.flush_all()
        query = Query(self)
        found = [query.where(self._search_node(domain)) for domain in domains]
        whole = [sa.true() if where is None else where for where in found]
        count = sa.func.count()
        stmt = (
            sa.select(*(count.filter(where).label(f"n{i}") for i, where in enumerate(whole)))
            .select_from(query.from_clause())
            .where(sa.or_(*whole))
        )
        return list(self.env.cr.execute(stmt).one())

    # ================================================================ copy
    @api.readonly
    def copy_data(self, default: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        """Values to create copies of the records (``default`` overrides them). Fields hidden
        from the user (``private``, ``groups``) are left out: they could not write them."""
        default = dict(default or {})
        hidden = {
            name for name, field in self._fields.items()
            if not self.env.su
            and (field.private or (field.groups and not self._user_in_groups(field.groups)))
        }  # fmt: skip
        result = []
        for record in self:
            vals: dict[str, Any] = {}
            for name, field in self._fields.items():
                if name in default or not field.copy or name in MAGIC_FIELDS or name == "id":
                    continue
                if name in hidden:
                    continue
                if field.type == "one2many":
                    lines = field.__get__(record)
                    inverse = field.inverse_name
                    vals[name] = [("create", 0, line) for line in lines.copy_data({inverse: None})]
                    for line in vals[name]:
                        line[2].pop(inverse, None)
                else:
                    vals[name] = field.convert_to_write(field.__get__(record), record)
            vals.update(default)
            result.append(vals)
        return result

    def copy(self, default: Mapping[str, Any] | None = None) -> Self:
        """Duplicate the records; returns the copies."""
        return self.create(self.copy_data(default))

    # ================================================================ constraints
    def _check_same_company(self) -> None:
        """``Many2one(same_company=True)``: the linked records belong to the record's company
        (the current company for ``per_company`` fields), or to no company."""
        records = self.sudo()
        current = None
        for field in self._fields.values():
            if not getattr(field, "same_company", False):
                continue
            targets = records.mapped(field.name)
            if not targets:
                continue
            targets.mapped("company_id")  # one query for the batch
            for record in records:
                target = record[field.name]
                if not target or not target.company_id:
                    continue
                if field.per_company:
                    current = self.env.company if current is None else current
                    company = current
                else:
                    company = record.company_id
                if target.company_id != company:
                    raise ValidationError(
                        _(
                            "{record}: {field} {target!r} belongs to {company_id}, not to {company}.",
                            record=record.display_name,
                            field=field.string,
                            target=target.display_name,
                            company_id=target.company_id.name,
                            company=company.name if company else "every company",
                        )
                    )

    def _validate_constraints(self, names: set[str]) -> None:
        if not self._ids:
            return
        for method_name, fnames in self.pool.constraint_methods.get(self._name, ()):
            if names.intersection(fnames):
                getattr(self, method_name)()

    # ================================================================ in-memory records
    @api.private
    def new(
        self,
        values: Mapping[str, Any] | None = None,
        origin: BaseModel | None = None,
        ref: Any = None,
    ) -> Self:
        """An in-memory record (never written to the database), e.g. for onchange.

        ``origin`` is the real record being edited; fields not given read from it.
        """
        origin_id = origin._ids[0] if origin is not None and origin._ids else None
        record = self.browse((NewId(origin_id, ref),))
        if values:
            record._update_new_records(values)
        return record

    def _update_new_records(self, values: Mapping[str, Any]) -> None:
        """Assign ``values`` on in-memory records (cache only) and propagate dependencies."""
        transaction = self.env.transaction
        names = []
        for name, value in values.items():
            field = self._fields.get(name)
            if field is None:
                raise ValueError(f"invalid field {self._name}.{name}")
            before: dict[Any, Any] = {}
            if field.type == "many2one":
                cache = transaction.cache[field]
                before = {id_: cache.get(id_) for id_ in self._ids}
            for record in self:
                transaction.cache[field][record._ids[0]] = field.convert_to_cache(value, record)
            if field.type == "many2one" and self.pool.inverse_one2many.get(field):
                self._update_one2many_caches(field, before)
            names.append(name)
        if self._name in self.pool.amounts:
            self._round_amounts(names)
        self._modified(names)

    def _apply_commands_in_memory(
        self, field: f.Field[Any], commands: list[Any]
    ) -> tuple[Any, ...]:
        """The new value of x2many ``field`` on in-memory record ``self`` after ``commands``."""
        comodel = self.env[field.comodel_name]
        # a record edited in a form: the commands change the lines it has in the database
        ids: list[Any] = list(self[field.name]._ids) if self._ids else []
        inverse = field.inverse_name if field.type == "one2many" else None
        for op, rid, payload in commands:
            if op == "create":
                vals = dict(payload or {})
                if inverse:
                    vals[inverse] = self
                ids.append(comodel.new(vals)._ids[0])
            elif op == "update":
                target = comodel.browse(rid)
                if type(rid) is int:
                    replacement = comodel.new(
                        {**({inverse: self} if inverse else {}), **payload}, origin=target
                    )
                    ids = [replacement._ids[0] if i == rid else i for i in ids]
                else:
                    target._update_new_records(payload)
            elif op in ("delete", "unlink"):
                ids = [i for i in ids if i != rid]
            elif op == "link":
                if rid not in ids:
                    ids.append(rid)
            elif op == "clear":
                ids = []
            elif op == "set":
                ids = list(payload)
        return tuple(ids)

    @api.readonly
    def onchange(
        self,
        values: Mapping[str, Any],
        field_names: str | Sequence[str],
        fields_spec: Sequence[str] | None = None,
        parent: Mapping[str, Any] | None = None,
        totals: Mapping[str, Sequence[str]] | None = None,
    ) -> dict[str, Any]:
        """Simulate editing a form.

        ``values`` are the form's current values, ``field_names`` the fields the user just
        changed (empty for a new form, which then gets defaults, and to ask what else unsaved
        ``values`` of a record change). Returns
        ``{"value": {changed fields}, "warnings": [...]}`` for the fields in ``fields_spec``
        (read-only ones also unchanged, when ``values`` does not tell what the form shows);
        rows of a One2many that do not exist yet are given by their values, others by id.

        ``parent`` is the record a line is edited in, when its changes are not saved yet:
        ``{"field": the line's Many2one to it, "id": its id or None, "values": its changes}``,
        with a ``parent`` of its own when it is a line itself. ``totals`` asks for aggregates of
        all lines of a field as they are now (``{"line_ids": ["subtotal:sum"]}``), answered in
        ``"totals"``.
        """
        if isinstance(field_names, str):
            field_names = [field_names] if field_names else []
        names = (
            list(fields_spec) if fields_spec else [n for n in self._fields if n not in MAGIC_FIELDS]
        )
        origin = self[:1] if self._ids else None
        start = dict(values)
        if not field_names and origin is None:
            start = {**self.default_get([n for n in self._fields if n not in values]), **start}
        elif origin is None:
            # the form does not send what it shows of read-only fields: a new record has their
            # defaults, or a change would take its status away
            unsent = [
                name for name, field in self._fields.items()
                if field.readonly and not field.compute and name not in values
                and name not in MAGIC_FIELDS
            ]  # fmt: skip
            given = self.default_get(unsent)
            start = {**{name: given[name] for name in unsent if name in given}, **start}
        if parent is not None:
            holder = self._holding(parent)
            start[parent["field"]] = holder
            names = [name for name in names if name != parent["field"]]
        # the form as the client knew it, then the user's change on top of it
        record = self.new({k: v for k, v in start.items() if k not in field_names}, origin=origin)
        if parent is not None:
            record._join_lines(self._fields[parent["field"]])

        def snapshot() -> dict[str, Any]:
            result = {}
            for name in names:
                field = self._fields[name]
                convert = getattr(field, "convert_to_onchange", field.convert_to_read)
                if name != "id":
                    result[name] = convert(record[name], record)
            return result

        before = snapshot() if field_names else {}
        changes = {name: start[name] for name in field_names if name in start}
        if changes:
            record._update_new_records(changes)
        warnings: list[Any] = []
        # a new form: also what its defaults change; a record with unsaved values: nothing more
        changed = list(field_names) or (list(start) if origin is None else [])
        for name in changed:
            for method_name in self.pool.onchange_methods.get(self._name, {}).get(name, ()):
                result = getattr(record, method_name)()
                if isinstance(result, Mapping) and result.get("warning"):
                    warnings.append(result["warning"])
        after = snapshot()

        def news(name: str) -> bool:
            # computed fields always: the form does not send what it shows of them, which may
            # come from a change taken back since
            field = self._fields[name]
            unsent = (
                field.readonly
                and name not in values
                and field.type not in ("one2many", "many2many")
            )
            return unsent or name not in before or before[name] != after[name]

        value = {name: after[name] for name in after if news(name)}
        for name in field_names:
            value.pop(name, None)
        result = {"value": value, "warnings": warnings}
        if totals:
            for name in totals:
                if name not in self._fields or not self._fields[name].type.endswith("2many"):
                    raise ValueError(f"{self._name}.{name} has no lines to add up")
            self._check_field_access(totals, "read")
            result["totals"] = {name: record[name]._line_totals(of) for name, of in totals.items()}
        return result

    def _holding(self, parent: Mapping[str, Any]) -> BaseModel:
        """The in-memory record that ``parent`` of :meth:`onchange` describes."""
        field = self._fields.get(str(parent.get("field")))
        if field is None or field.type != "many2one":
            raise ValueError(f"the parent of a line of {self._name} is given by a Many2one field")
        comodel = self.env[field.comodel_name]
        values = dict(parent.get("values") or {})
        if parent.get("parent") is not None:
            values[parent["parent"]["field"]] = comodel._holding(parent["parent"])
        origin = comodel.browse(parent["id"]) if parent.get("id") else None
        return comodel.new(values, origin=origin)

    def _join_lines(self, field: f.Field[Any]) -> None:
        """Put this in-memory line among those of the record its Many2one ``field`` holds: in
        the place of the line it is a new version of, or after them."""
        holder = self[field.name]
        (id_,) = self._ids
        origin = getattr(id_, "origin", None)
        for many in self.pool.inverse_one2many.get(field, ()):
            known = [line for line in holder[many.name]._ids if line is not id_]
            place = next(
                (i for i, line in enumerate(known)
                 if origin is not None and getattr(line, "origin", line) == origin), None
            )  # fmt: skip
            if place is None:
                known.append(id_)
            else:
                known[place] = id_
            lines = tuple(known)
            self.env.transaction.cache[many][holder._ids[0]] = lines
            holder._modified([many.name])

    # ================================================================ transient models
    @api.private
    def _transient_vacuum(self) -> int:
        """Delete transient records older than ``_transient_max_hours``; returns the count."""
        if not self._transient:
            return 0
        from datetime import timedelta

        limit = f.Datetime.now() - timedelta(hours=self._transient_max_hours)
        old = self.sudo().with_context(active_test=False).search([("create_date", "<", limit)])
        count = len(old)
        old.unlink()
        return count


class _protecting:
    """Mark ``{field: ids}`` as being computed, so dependency propagation leaves them alone."""

    def __init__(self, transaction: Any, protected: Mapping[f.Field[Any], Sequence[Any]]) -> None:
        self.transaction = transaction
        self.protected = {
            field: set(ids) - transaction.protected.get(field, set())
            for field, ids in protected.items()
        }

    def __enter__(self) -> None:
        for field, ids in self.protected.items():
            self.transaction.protected[field].update(ids)

    def __exit__(self, *_: object) -> None:
        for field, ids in self.protected.items():
            self.transaction.protected[field].difference_update(ids)


def _as_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


class _SqlErrors:
    """Turn database constraint violations into ValidationErrors with the declared message."""

    def __init__(self, model: BaseModel) -> None:
        self.model = model

    def __enter__(self) -> None:
        return None

    def __exit__(self, exc_type: Any, exc: BaseException | None, tb: Any) -> bool:
        if isinstance(exc, db_errors.IntegrityError):
            pool = self.model.pool
            message = pool.constraint_messages.get(exc.constraint or "")
            if message is None and isinstance(exc, db_errors.UniqueViolation):
                message = pool.match_unique_message(str(exc))
            if callable(message):  # of a custom field: made in the language of the user
                raise ValidationError(str(message())) from exc
            if message:
                terms = registry_catalog(pool, self.model.env.context.get("lang"))
                raise ValidationError(terms.get(message, message)) from exc
        return False


class Model(BaseModel):
    """A persistent model with a table."""

    __slots__ = ()
    _abstract = False


class TransientModel(Model):
    """A model for wizards: rows older than ``_transient_max_hours`` are vacuumed."""

    __slots__ = ()
    _transient = True


class QueryModel(BaseModel):
    """A read-only model whose records are the rows of a query, for reports that join, union or
    aggregate other models::

        class SalesReport(models.QueryModel):
            _name = "sales.report"

            customer_id = fields.Many2one("contact.contact")
            amount = fields.Float()

            @classmethod
            def _query(cls, tables):
                order = tables["shop.order"]
                return sa.select(order.c.id, order.c.customer_id, order.c.amount_total.label("amount"))

    ``_query`` is called once per registry with a mapping of the models' tables, by model name,
    and selects a unique ``id`` and one column per stored field. The query is read as a subquery
    of every search, so domains, access rules, groups and sums work as on any model and the
    database plans the whole; nothing is created in the database. The records cannot be written.
    """

    __slots__ = ()
    _abstract = False
    _virtual = True
    _log_access = False
    _follow_changes = False

    @classmethod
    def _query(cls, tables: Mapping[str, Any]) -> Any:
        raise NotImplementedError(f"{cls._name}: define _query")

    def _refuse(self) -> NoReturn:
        raise UserError(_("{value}: these records are the result of a query and cannot be changed.", value=self._description or self._name))  # fmt: skip

    def create(self, vals_list: Any) -> Self:
        self._refuse()

    def write(self, vals: Mapping[str, Any]) -> bool:
        self._refuse()

    def unlink(self) -> bool:
        self._refuse()


class AbstractModel(BaseModel):
    """A model without table: mixins and shared behaviour."""

    __slots__ = ()
    _abstract = True


# Rule compilation helper used by sys.access (kept here so the ORM owns the Node types).
def any_of(nodes: Sequence[Node]) -> Node | None:
    """OR of record-rule domains; ``None`` when one of them allows everything."""
    if not nodes or any(node == TRUE for node in nodes):
        return None
    return normalize(Or(tuple(nodes)))
