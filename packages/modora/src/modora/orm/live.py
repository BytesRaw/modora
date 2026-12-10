# SPDX-License-Identifier: Apache-2.0
"""Parts of a registry defined by database rows and patched in place: custom fields (P11.10)
and event subscriptions (P11.11). Each has a stamp in ``sys_registry_signal`` bumped when its
rows change; :func:`sync` brings a registry up to date with them."""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa

from modora.orm import custom_fields, events

if TYPE_CHECKING:
    from modora.db import Cursor
    from modora.orm.registry import Registry

_SIGNAL = sa.table(
    "sys_registry_signal", sa.column("id", sa.Integer), sa.column("sequence", sa.Integer)
)


def stale(registry: Registry, signals: dict[int, int]) -> bool:
    """Whether a part of ``registry`` is behind the stamps in ``signals`` (no query)."""
    return (
        ("sys.custom_field" in registry and registry.custom_stamp != signals.get(5, 0))
        or ("sys.webhook" in registry and registry.events_stamp != signals.get(6, 0))
    )  # fmt: skip


def sync(registry: Registry, cr: Cursor) -> None:
    """Reload what changed since ``registry`` last synced: no query in requests (their
    signals are read anyway), else one to read the stamps."""
    if "sys.custom_field" not in registry and "sys.webhook" not in registry:
        return
    signals = getattr(cr, "signals", None)
    if signals is None:
        rows = cr.execute(sa.select(_SIGNAL.c.id, _SIGNAL.c.sequence)).all()
        signals = {int(row.id): int(row.sequence) for row in rows}
    if not stale(registry, signals):
        return
    custom_fields.sync(registry, cr, signals.get(5, 0))
    events.sync(registry, cr, signals.get(6, 0))
