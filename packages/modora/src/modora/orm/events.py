# SPDX-License-Identifier: Apache-2.0
"""Model events for the transactional outbox (P11.11).

``create``, ``write`` and ``unlink`` record an event when something subscribes to it, and
code records custom ones with :func:`emit`. Events are kept on the ORM transaction and written
to ``sys_event`` when it flushes, so they commit or roll back with the change (a savepoint
that rolls back drops them too); a job queued in the same transaction fans them out
(``sys.event._dispatch``).

What is subscribed to lives in the registry (``registry.event_interest``: model → what it
records), so a write of a model nobody listens to costs nothing. Subscriptions come from the
database (active ``sys.webhook`` and ``sys.automation_rule`` rows) and are kept in step like custom fields: a stamp
(``sys_registry_signal`` row 6) bumped when they change, compared by :func:`sync` at the start
of each request and job.

Events are grouped: one row per model, kind, changed fields and user holds the ids of every
record concerned, so 10,000 writes of one transaction become one row and one ``INSERT``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa

if TYPE_CHECKING:
    from modora.db import Cursor
    from modora.orm.models import BaseModel
    from modora.orm.registry import Registry

KINDS = ("create", "write", "unlink")
"""The events the ORM records by itself; other names are custom events (:func:`emit`)."""

#: Models whose changes never become events (the outbox itself and its plumbing).
SILENT = frozenset(
    {"sys.event", "sys.job", "sys.webhook", "sys.webhook.delivery", "sys.webhook.inbound",
     "sys.automation_rule", "sys.automation_action", "sys.automation_run", "sys.bus",
     "sys.session", "sys.audit", "auth.throttle"}
)  # fmt: skip

_STAMP_ID = 6  # row of sys_registry_signal counting changes of subscriptions
_SIGNAL = sa.table(
    "sys_registry_signal", sa.column("id", sa.Integer), sa.column("sequence", sa.Integer)
)
_MAGIC = frozenset({"create_uid", "create_date", "write_uid", "write_date"})

CHAIN = "automation_chain"
"""Context key: the ids of the automation rules running, outermost first."""


@dataclass(frozen=True)
class Interest:
    """What a model records: ``write`` is None for no write events, an empty set for writes
    of any field, else the fields whose writes count."""

    create: bool = False
    write: frozenset[str] | None = None
    unlink: bool = False
    custom: frozenset[str] = frozenset()

    def merge(self, other: Interest) -> Interest:
        if self.write is None or other.write is None:
            write = self.write if other.write is None else other.write
        elif not self.write or not other.write:
            write = frozenset()
        else:
            write = self.write | other.write
        return Interest(
            create=self.create or other.create,
            write=write,
            unlink=self.unlink or other.unlink,
            custom=self.custom | other.custom,
        )


@dataclass
class Pending:
    """The events of a transaction not written yet: ``groups[(model, kind, fields, uid,
    chain)]`` lists record ids; custom events with a payload are kept one by one in
    ``single``. ``chain`` lists the automation rules whose actions caused the change (the
    context key :data:`CHAIN`), for their loop guard."""

    groups: dict[tuple[str, str, tuple[str, ...], int, tuple[int, ...]], list[int]] = field(
        default_factory=dict
    )
    single: list[tuple[str, str, tuple[int, ...], int, Any, tuple[int, ...]]] = field(
        default_factory=list
    )

    def __bool__(self) -> bool:
        return bool(self.groups or self.single)


# ---------------------------------------------------------------- recording
def record_create(records: BaseModel) -> None:
    interest = records.pool.event_interest.get(records._name)
    if interest is not None and interest.create:
        _add(records, "create", ())


def record_write(records: BaseModel, names: Iterable[str]) -> None:
    interest = records.pool.event_interest.get(records._name)
    if interest is None or interest.write is None:
        return
    changed = sorted(set(names) - _MAGIC)
    if not changed or (interest.write and interest.write.isdisjoint(changed)):
        return
    _add(records, "write", tuple(changed))


def record_unlink(records: BaseModel) -> None:
    interest = records.pool.event_interest.get(records._name)
    if interest is not None and interest.unlink:
        _add(records, "unlink", ())


CHANGES = "records.changed"
"""Key of the cursor's pre-commit data: ``{model: {id: None}}`` of the records changed."""
MAX_CHANGED = 200
"""More changed records than this are told as "many" (no ids)."""


def followed(models: Mapping[str, Any]) -> frozenset[str]:
    """The models whose changes open lists and forms follow (P13.9): stored ones that are not
    plumbing; none without the bus."""
    if "sys.bus" not in models:
        return frozenset()
    return frozenset(
        name for name, cls in models.items()
        if not cls._abstract and not cls._transient and not cls._virtual
        and name not in SILENT and not name.startswith("sys.") and cls._follow_changes
    )  # fmt: skip


def record_change(records: BaseModel) -> None:
    """Tell the clients that show records of this model that these changed: one bus message
    per model on ``records:<model>`` when the transaction commits, with the ids, the user and
    the page that made the change. Callers check ``registry.followed`` first."""
    cr = records.env.cr
    changes: dict[str, dict[int, None]] | None = cr.precommit.data.get(CHANGES)
    if changes is None:
        changes = cr.precommit.data[CHANGES] = {}
        env = records.env

        def send() -> None:
            env["sys.bus"]._send_many(
                (
                    f"records:{model}",
                    "records/changed",
                    {"model": model, "ids": list(ids) if len(ids) <= MAX_CHANGED else None,
                     "uid": env.uid, "client": cr.client},
                )
                for model, ids in changes.items()
            )  # fmt: skip

        cr.precommit.add(send)
    found = changes.setdefault(records._name, {})
    if len(found) <= MAX_CHANGED:
        found.update((id_, None) for id_ in records._ids[: MAX_CHANGED + 1] if type(id_) is int)


def emit(records: BaseModel, name: str, payload: Mapping[str, Any] | None = None) -> bool:
    """Record the custom event ``name`` for ``records`` (with an optional JSON ``payload``)
    when something subscribes to it; returns whether it was recorded."""
    if name in KINDS or not name:
        raise ValueError(f"{name!r} is not a custom event name")
    interest = records.pool.event_interest.get(records._name)
    if interest is None or name not in interest.custom:
        return False
    ids = tuple(id_ for id_ in records._ids if type(id_) is int)
    if payload is None:
        _add(records, name, ())
    elif ids:
        pending = records.env.transaction.events
        pending.single.append(
            (records._name, name, ids, records.env.uid, dict(payload), _chain(records))
        )
    return True


def _add(records: BaseModel, kind: str, names: tuple[str, ...]) -> None:
    ids = [id_ for id_ in records._ids if type(id_) is int]
    if not ids:
        return
    pending = records.env.transaction.events
    key = (records._name, kind, names, records.env.uid, _chain(records))
    pending.groups.setdefault(key, []).extend(ids)


def _chain(records: BaseModel) -> tuple[int, ...]:
    return tuple(records.env.context.get(CHAIN) or ())


def rows(pending: Pending) -> list[dict[str, Any]]:
    """The ``sys_event`` rows (without magic columns) for ``pending`` events."""
    found: list[dict[str, Any]] = []
    for (model, kind, names, uid, chain), ids in pending.groups.items():
        found.append({"model": model, "event": kind, "res_ids": list(dict.fromkeys(ids)),
                      "field_names": list(names), "payload": None, "user_id": uid,
                      "chain": list(chain)})  # fmt: skip
    for model, kind, ids, uid, payload, chain in pending.single:
        found.append({"model": model, "event": kind, "res_ids": list(ids), "field_names": [],
                      "payload": payload, "user_id": uid, "chain": list(chain)})  # fmt: skip
    return found


# ---------------------------------------------------------------- subscriptions
def parse_names(text: str | None) -> tuple[str, ...]:
    """Names from a comma- or line-separated text, in order, without duplicates."""
    if not text:
        return ()
    parts = (part.strip() for line in text.splitlines() for part in line.split(","))
    return tuple(dict.fromkeys(part for part in parts if part))


def load(registry: Registry, cr: Cursor) -> dict[str, Interest]:
    """What every model records, from the active subscriptions in the database."""
    found: dict[str, Interest] = {}

    def add(model: str, interest: Interest) -> None:
        if model in SILENT or model not in registry:
            return
        current = found.get(model)
        found[model] = interest if current is None else current.merge(interest)

    if "sys.webhook" in registry:
        table = registry["sys.webhook"]._sa_table
        stmt = sa.select(
            table.c.model, table.c.on_create, table.c.on_write, table.c.write_fields,
            table.c.on_unlink, table.c.custom_events,
        ).where(table.c.active.is_(True))  # fmt: skip
        for row in cr.execute(stmt).all():
            add(row.model, Interest(
                create=bool(row.on_create),
                write=frozenset(parse_names(row.write_fields)) if row.on_write else None,
                unlink=bool(row.on_unlink),
                custom=frozenset(parse_names(row.custom_events)),
            ))  # fmt: skip
    if "sys.automation_rule" in registry:
        table = registry["sys.automation_rule"]._sa_table
        stmt = sa.select(
            table.c.model, table.c.trigger, table.c.write_fields, table.c.event_name
        ).where(table.c.active.is_(True), table.c.trigger.in_(RULE_TRIGGERS))
        for row in cr.execute(stmt).all():
            add(row.model, rule_interest(row.trigger, row.write_fields, row.event_name))
    return {model: interest for model, interest in found.items() if _records(interest)}


RULE_TRIGGERS = ("create", "write", "create_or_write", "unlink", "event")
"""Automation rule triggers that come from model events."""


def rule_interest(trigger: str, write_fields: str | None, event_name: str | None) -> Interest:
    """What an automation rule with this trigger subscribes to."""
    writes = frozenset(parse_names(write_fields))
    return Interest(
        create=trigger in ("create", "create_or_write"),
        write=writes if trigger in ("write", "create_or_write") else None,
        unlink=trigger == "unlink",
        custom=frozenset([event_name]) if trigger == "event" and event_name else frozenset(),
    )


def _records(interest: Interest) -> bool:
    return interest.create or interest.unlink or interest.write is not None or bool(interest.custom)


def install(registry: Registry, interest: Mapping[str, Interest]) -> None:
    """Make ``interest`` what the registry records (a new dict: readers never see it half
    built)."""
    registry.event_interest = dict(interest)


def read_stamp(cr: Cursor) -> int:
    signals = getattr(cr, "signals", None)
    if signals is not None:
        return signals.get(_STAMP_ID, 0)
    stmt = sa.select(_SIGNAL.c.sequence).where(_SIGNAL.c.id == _STAMP_ID)
    return int(cr.execute(stmt).scalar() or 0)


def sync(registry: Registry, cr: Cursor, stamp: int | None = None) -> None:
    """Load the subscriptions when the stamp moved since the registry last synced."""
    if "sys.webhook" not in registry:
        return
    if stamp is None:
        stamp = read_stamp(cr)
    if stamp == registry.events_stamp:
        return
    install(registry, load(registry, cr))
    registry.events_stamp = stamp


def reload(registry: Registry, cr: Cursor) -> None:
    """Load the subscriptions this transaction sees (it changed them); the next :func:`sync`
    reads them again."""
    install(registry, load(registry, cr))
    registry.events_stamp = None


def bump_stamp(cr: Cursor) -> None:
    """Count a change of subscriptions (at commit), so every process syncs its registry."""
    stmt = (
        sa.update(_SIGNAL).where(_SIGNAL.c.id == _STAMP_ID).values(sequence=_SIGNAL.c.sequence + 1)
    )
    if cr.execute(stmt).rowcount == 0:  # type: ignore[attr-defined]
        cr.execute(sa.insert(_SIGNAL).values(id=_STAMP_ID, sequence=1))


def matches(
    event: str, names: Sequence[str], on_create: bool, on_write: bool, write_fields: Sequence[str],
    on_unlink: bool, custom_events: Sequence[str],
) -> bool:  # fmt: skip
    """Whether a subscription with these settings wants an ``event`` that changed ``names``."""
    if event == "create":
        return on_create
    if event == "write":
        return on_write and (not write_fields or not set(write_fields).isdisjoint(names))
    if event == "unlink":
        return on_unlink
    return event in custom_events
