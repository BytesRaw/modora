# SPDX-License-Identifier: Apache-2.0
"""Writing who is present (``sys.presence``) from the open bus connections of a process
(:class:`modora.bus.BusHub`); what it means is in ``modora.addons.base.models.sys_presence``."""

from __future__ import annotations

from collections.abc import Collection
from datetime import timedelta

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql, sqlite

from modora.db import Database
from modora.orm.fields import Datetime

__all__ = ["BEAT", "CHANNEL", "GRACE", "beat"]

BEAT = 15.0
"""Seconds between two writes of a process: with :data:`GRACE`, a closed browser shows as
offline within a minute."""
GRACE = timedelta(seconds=40)
"""How long a user stays present after the last write."""
CHANNEL = "presence"
"""The bus channel telling who came and went."""
NOTIFY_CHANNEL = "sys_bus"

_TABLE = sa.table(
    "sys_presence",
    sa.column("user_id", sa.Integer()),
    sa.column("state", sa.String()),
    sa.column("seen", sa.DateTime()),
    sa.column("used", sa.DateTime()),
    sa.column("looking", sa.Boolean()),
)
_USER = sa.table("auth_user", sa.column("id", sa.Integer()))
_BUS = sa.table(
    "sys_bus",
    sa.column("channel", sa.String()),
    sa.column("message", sa.JSON()),
    sa.column("date", sa.DateTime()),
)


def beat(
    database: Database,
    here: Collection[int],
    active: Collection[int],
    looking: Collection[int] | None = None,
    left: Collection[int] = (),
) -> dict[int, str]:
    """Write that the users ``here`` have a page open, those ``active`` one in use, and tell
    everybody's changes since (:data:`GRACE` over included) on the bus; returns them.

    ``looking`` are those of the active who have it in front of them (all, when not given), and
    ``left`` those who had a page of this process there and have none any more. Who still looks at
    one of another process is written again by its next beat."""
    looking = set(active if looking is None else looking)
    now = Datetime.now()
    since = now - GRACE
    insert = postgresql.insert if database.dialect == "postgresql" else sqlite.insert
    t = _TABLE.c
    state = sa.case(
        (t.used >= since, "online"), (t.seen >= since, "away"), else_="offline"
    )  # fmt: skip
    engine = database.engine
    if database.dialect == "postgresql":
        # several processes write the same rows: they wait for each other instead of failing
        engine = engine.execution_options(isolation_level="READ COMMITTED")
    with engine.begin() as conn:
        for users, values in (
            (sorted(set(here) - set(active)), {"seen": now}),
            (sorted(set(active) - looking), {"seen": now, "used": now}),
            (sorted(looking), {"seen": now, "used": now, "looking": True}),
        ):
            if users:
                # from auth_user: someone deleted meanwhile must not hold up the others
                rows = sa.select(
                    _USER.c.id, sa.literal("offline"), sa.literal(now, sa.DateTime()),
                    sa.literal(values.get("used"), sa.DateTime()),
                    sa.literal("looking" in values, sa.Boolean()),
                ).where(_USER.c.id.in_(users)).order_by(_USER.c.id)  # fmt: skip
                stmt = insert(_TABLE).from_select(
                    ["user_id", "state", "seen", "used", "looking"], rows
                )
                conn.execute(stmt.on_conflict_do_update(index_elements=["user_id"], set_=values))
        gone = sorted(set(left) - looking)
        if gone:
            conn.execute(sa.update(_TABLE).where(t.user_id.in_(gone)).values(looking=False))
        changed = {
            row.user_id: row.state
            for row in conn.execute(
                sa.update(_TABLE).where(t.state != state).values(state=state)
                .returning(t.user_id, t.state)
            )
        }  # fmt: skip
        if changed:
            message = {"type": "presence/changed",
                       "payload": {str(uid): value for uid, value in changed.items()}}  # fmt: skip
            conn.execute(sa.insert(_BUS).values(channel=CHANNEL, message=message, date=now))
            if database.dialect == "postgresql":
                conn.execute(sa.select(sa.func.pg_notify(NOTIFY_CHANNEL, "")))
    return changed
