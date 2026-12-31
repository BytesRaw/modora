# SPDX-License-Identifier: Apache-2.0
"""Environments and the per-transaction ORM state (cache, pending writes, recomputations)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator, Mapping
from typing import TYPE_CHECKING, Any, Literal, overload
from zoneinfo import ZoneInfo

from modora.exceptions import MissingError
from modora.orm.events import Pending
from modora.tools import timezones
from modora.tools.i18n import _
from modora.tools.rounding import round_half_up

if TYPE_CHECKING:
    from modora.db import Cursor
    from modora.orm.fields import Field
    from modora.orm.models import BaseModel
    from modora.orm.registry import Registry

__all__ = ["SUPERUSER_ID", "Environment", "NewId", "Transaction", "frozendict"]

SUPERUSER_ID = 1
"""Id of the root user. Code running as root (``su=True``) bypasses access checks."""


class frozendict(dict[str, Any]):
    """An immutable, hashable dict, used for contexts."""

    __slots__ = ()

    def _readonly(self, *args: Any, **kwargs: Any) -> None:
        raise TypeError("frozendict is read-only")

    __setitem__ = __delitem__ = clear = pop = popitem = setdefault = update = _readonly  # type: ignore[assignment]

    def __hash__(self) -> int:  # type: ignore[override]
        return hash(_freeze(self))


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return frozenset((key, _freeze(item)) for key, item in value.items())
    if isinstance(value, list | tuple | set | frozenset):
        return tuple(_freeze(item) for item in value)
    return value


AUDIENCE = "access_audience"
"""Context key: ids of the users an answer is for (:attr:`Environment.audience`)."""


def _audience(value: Any) -> tuple[int, ...]:
    """The audience in a context: it can only take rights away, so any client may send it."""
    if not isinstance(value, list | tuple):
        return ()
    return tuple(sorted({uid for uid in value if type(uid) is int}))


class NewId:
    """Id of an in-memory record (``model.new(...)``). Falsy, unique, hashable by identity.

    ``origin`` is the id of the real record the new record was made from, if any.
    """

    __slots__ = ("origin", "ref")

    def __init__(self, origin: int | None = None, ref: Any = None) -> None:
        self.origin = origin
        self.ref = ref

    def __bool__(self) -> bool:
        return False

    def __repr__(self) -> str:
        if self.origin:
            return f"<NewId origin={self.origin}>"
        return f"<NewId {self.ref!r}>" if self.ref is not None else "<NewId>"


class Transaction:
    """ORM state shared by every environment on one cursor.

    * ``cache[field][id]``: field values in cache format,
    * ``dirty[field]``: ids whose cached value is not written to the database yet,
    * ``tocompute[field]``: ids whose stored computed value must be recomputed,
    * ``protected[field]``: ids whose value is being computed right now,
    * ``tracking[model][id]``: ``(uid, {field name: old cache value})`` of tracked fields
      written since the last flush (:meth:`BaseModel._track_changes`),
    * ``trace``: when a list, every ``(kind, model, ids)`` created, written or deleted is added
      to it (what trying a script shows),
    * ``places[currency id]``: the decimals of the currencies that amounts were rounded to
      (``None``: another step), for :meth:`rounded`,
    * ``events``: model events not written to ``sys_event`` yet (:mod:`modora.orm.events`).
    """

    def __init__(self, registry: Registry, cr: Cursor) -> None:
        self.registry = registry
        self.cr = cr
        self.envs: dict[tuple[Any, ...], Environment] = {}
        self.cache: defaultdict[Field[Any], dict[Any, Any]] = defaultdict(dict)
        self.dirty: defaultdict[Field[Any], set[int]] = defaultdict(set)
        self.tocompute: defaultdict[Field[Any], set[Any]] = defaultdict(set)
        self.protected: defaultdict[Field[Any], set[Any]] = defaultdict(set)
        self.access_cache: dict[tuple[Any, ...], Any] = {}
        self.tracking: dict[str, dict[int, tuple[int, dict[str, Any]]]] = {}
        self.places: dict[Any, int | None] = {}
        self.events = Pending()
        self.trace: list[tuple[str, str, tuple[Any, ...]]] | None = None

    @property
    def root_env(self) -> Environment:
        """A superuser environment on this transaction (used for flushing and recomputing)."""
        return Environment(self.cr, SUPERUSER_ID, {}, su=True)

    def flush(self) -> None:
        """Recompute pending fields and write pending values (cursor hook)."""
        if self.dirty or self.tracking or self.events or any(self.tocompute.values()):
            self.root_env.flush_all()

    def reset(self) -> None:
        """Forget all cached state (cursor hook, after a rollback)."""
        self.cache.clear()
        self.dirty.clear()
        self.tocompute.clear()
        self.protected.clear()
        self.access_cache.clear()
        self.tracking.clear()
        self.places.clear()
        self.events = Pending()

    def rounded(self, currency: Field[Any], id_: Any, value: float) -> float | None:
        """``value`` rounded to the currency that the field ``currency`` of record ``id_``
        names, by dictionary lookups only (there are many amounts); ``None`` when they do not
        tell."""
        pending = self.tocompute.get(currency)
        if pending and id_ in pending:
            return None
        places = self.places.get(self.cache[currency].get(id_))
        return None if places is None else round_half_up(value, places)

    def invalidate(self, fields: Any = None, ids: Any = None) -> None:
        """Drop cached values of ``fields`` (all if None) for ``ids`` (all if None).

        Dirty values must be flushed before; they are dropped too.
        """
        targets = list(self.cache) if fields is None else list(fields)
        for field in targets:
            if ids is None:
                self.cache.pop(field, None)
                self.dirty.pop(field, None)
            else:
                field_cache = self.cache.get(field)
                if field_cache:
                    for id_ in ids:
                        field_cache.pop(id_, None)
                dirty = self.dirty.get(field)
                if dirty:
                    dirty.difference_update(ids)


class Environment(Mapping[str, "BaseModel"]):
    """The context of ORM calls: cursor, user, context and superuser flag.

    ``env["shop.order"]`` returns an empty recordset of the model. Environments are memoised
    per transaction, so ``Environment(cr, uid, ctx)`` twice returns the same object.
    """

    cr: Cursor
    uid: int
    context: frozendict
    su: bool
    audience: tuple[int, ...]
    """Users who will see what is read here (the context's :data:`AUDIENCE`): records and
    fields one of them may not read are out of reach, whatever the user's own rights are."""
    reach: tuple[tuple[int, ...], tuple[int, ...]]
    """What access rules depend on besides the user: the audience and the chosen companies. What
    a transaction keeps of access checks is kept for each."""
    registry: Registry
    transaction: Transaction

    def __new__(
        cls, cr: Cursor, uid: int, context: Mapping[str, Any] | None = None, su: bool = False
    ) -> Environment:
        transaction = cr.transaction
        if not isinstance(transaction, Transaction):
            if cr.registry is None:
                raise RuntimeError("the cursor is not attached to a registry")
            transaction = Transaction(cr.registry, cr)
            cr.transaction = transaction
        ctx = context if isinstance(context, frozendict) else frozendict(context or {})
        key = (uid, ctx, bool(su))
        env = transaction.envs.get(key)
        if env is None:
            env = object.__new__(cls)
            env.cr = cr
            env.uid = uid
            env.context = ctx
            env.su = bool(su)
            env.audience = _audience(ctx.get(AUDIENCE))
            companies = ctx.get("allowed_company_ids")
            env.reach = (
                env.audience, tuple(companies) if isinstance(companies, list | tuple) else ()
            )  # fmt: skip
            env.registry = transaction.registry
            env.transaction = transaction
            transaction.envs[key] = env
        return env

    # ------------------------------------------------------------ mapping protocol
    def __getitem__(self, model_name: str) -> BaseModel:
        return self.registry[model_name]._browse(self, (), ())

    def __iter__(self) -> Iterator[str]:
        return iter(self.registry)

    def __len__(self) -> int:
        return len(self.registry)

    def __contains__(self, model_name: object) -> bool:
        return model_name in self.registry

    def __eq__(self, other: object) -> bool:
        return self is other

    def __ne__(self, other: object) -> bool:
        return self is not other

    def __hash__(self) -> int:
        return object.__hash__(self)

    def __repr__(self) -> str:
        return f"<Environment uid={self.uid} su={self.su} context={dict(self.context)}>"

    # ------------------------------------------------------------ variants
    def __call__(
        self,
        cr: Cursor | None = None,
        user: int | BaseModel | None = None,
        context: Mapping[str, Any] | None = None,
        su: bool | None = None,
    ) -> Environment:
        """Return an environment with some attributes replaced."""
        uid = self.uid if user is None else (user if isinstance(user, int) else user.id)
        if su is None:
            su = self.su if user is None else False
        return Environment(
            self.cr if cr is None else cr,
            uid,  # type: ignore[arg-type]
            self.context if context is None else context,
            su,
        )

    # ------------------------------------------------------------ shortcuts
    @property
    def lang(self) -> str | None:
        return self.context.get("lang")

    @property
    def zone(self) -> ZoneInfo:
        """The time zone of who works (``context["tz"]``), UTC when it is not known: days,
        groups by period and files go by it, while datetimes are stored in UTC."""
        return timezones.zone(self.context.get("tz"))

    @property
    def user(self) -> BaseModel:
        """The current user as an ``auth.user`` record (superuser environment)."""
        return self(su=True)["auth.user"].browse(self.uid)

    @property
    def company(self) -> BaseModel:
        """The current company: the first of ``allowed_company_ids``, else the user's."""
        ids = self.context.get("allowed_company_ids")
        companies = self(su=True)["org.company"]
        if ids:
            return companies.browse(ids[0])
        user = self.user
        if "company_id" in user._fields:
            try:
                return user.company_id
            except MissingError:  # the user does not exist (yet)
                return companies
        return companies

    @property
    def companies(self) -> BaseModel:
        ids = self.context.get("allowed_company_ids")
        if ids:
            return self(su=True)["org.company"].browse(ids)
        return self.company

    def is_superuser(self) -> bool:
        return self.su

    @overload
    def ref(self, xml_id: str, raise_if_not_found: Literal[True] = True) -> BaseModel: ...

    @overload
    def ref(self, xml_id: str, raise_if_not_found: bool) -> BaseModel | None: ...

    def ref(self, xml_id: str, raise_if_not_found: bool = True) -> BaseModel | None:
        """Return the record with external id ``module.name``."""
        if "." not in xml_id:
            raise ValueError(f"external id must be 'module.name': {xml_id!r}")
        module, name = xml_id.split(".", 1)
        if "sys.external_id" in self.registry:
            found = self(su=True)["sys.external_id"].search_read(
                [("module", "=", module), ("name", "=", name)], ["model", "res_id"], limit=1
            )
            if found:
                record = self[found[0]["model"]].browse(found[0]["res_id"])
                if record.exists():
                    return record
        if raise_if_not_found:
            raise MissingError(_("external id not found: {xml_id}", xml_id=xml_id))
        return None

    # ------------------------------------------------------------ cache control
    def flush_all(self) -> None:
        """Recompute every pending field and write every pending value to the database."""
        transaction = self.transaction
        root = transaction.root_env
        for _round in range(100):
            # what is being computed right now is not pending: its compute method may search
            waiting = [
                (field, left) for field, ids in transaction.tocompute.items()
                if ids and (left := ids - transaction.protected.get(field, set()))
            ]  # fmt: skip
            if waiting:
                for field, ids in waiting:
                    root[field.model_name]._recompute_field(field, ids)
                continue
            models = {field.model_name for field, ids in transaction.dirty.items() if ids}
            if not models:
                if transaction.events:
                    # model events: written once their records are
                    pending, transaction.events = transaction.events, Pending()
                    if "sys.event" in transaction.registry:
                        root["sys.event"]._write_events(pending)
                    continue
                if not transaction.tracking:
                    return
                # changes of tracked fields: logged once everything is written
                tracking, transaction.tracking = transaction.tracking, {}
                for model_name, changes in sorted(tracking.items()):
                    root[model_name]._track_changes(changes)
                continue
            for model_name in sorted(models):
                root[model_name]._flush()
        raise RuntimeError("flush did not converge (cyclic computed fields?)")

    def invalidate_all(self, flush: bool = True) -> None:
        """Drop the whole cache (after flushing pending writes, unless ``flush=False``)."""
        if flush:
            self.flush_all()
        self.transaction.reset()
