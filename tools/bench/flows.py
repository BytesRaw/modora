# SPDX-License-Identifier: Apache-2.0
"""Reference flows of the shop app, shared by the benchmark suite (``bench_flows.py``, PLAN
P9.2) and the profiler (``profile_flows.py``, P9.1).

A *flow* is what a user or a program does: open a list of 80, 1,000 or 10,000 orders, open an
order's form, confirm 1,000 orders, read the dashboards' groups, import 50,000 contacts. Each
runs on a fresh database with the ``shop`` app installed (no demo data) and generated data.
"""

from __future__ import annotations

import os
import random
import time
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import sqlalchemy as sa

from modora.db import Database
from modora.modules import Loader
from modora.orm import SUPERUSER_ID, Command, Environment, Registry
from modora.tools import sql

ORDERS = int(os.environ.get("MODORA_BENCH_FLOW_ORDERS", "10000"))
CONFIRM = int(os.environ.get("MODORA_BENCH_FLOW_CONFIRM", "1000"))
IMPORT_ROWS = int(os.environ.get("MODORA_BENCH_FLOW_IMPORT", "50000"))
LIST_SPEC = {
    "name": {},
    "date": {},
    "customer_id": {"fields": {"display_name": {}}},
    "amount_total": {},
    "state": {},
}
FORM_SPEC = {
    "name": {}, "date": {}, "state": {}, "amount_total": {}, "note": {},
    "customer_id": {"fields": {"display_name": {}}},
    "currency_id": {"fields": {"display_name": {}}},
    "line_ids": {"fields": {"sequence": {}, "product": {}, "quantity": {}, "price": {},
                            "subtotal": {}}, "limit": 40},
}  # fmt: skip


@dataclass
class SqlLog:
    """Statements run while a flow runs: count and time per kind (SELECT, INSERT …)."""

    count: int = 0
    seconds: float = 0.0
    by_kind: dict[str, list[float]] = field(default_factory=dict)

    def add(self, statement: str, seconds: float) -> None:
        kind = statement.lstrip().split(" ", 1)[0].upper() or "?"
        self.count += 1
        self.seconds += seconds
        entry = self.by_kind.setdefault(kind, [0, 0.0])
        entry[0] += 1
        entry[1] += seconds


@contextmanager
def capture_sql(database: Database) -> Iterator[SqlLog]:
    """Record the statements the engine runs inside the block."""
    log = SqlLog()
    started: dict[int, float] = {}

    def before(_conn: Any, cursor: Any, *_: Any) -> None:
        started[id(cursor)] = time.perf_counter()

    def after(_conn: Any, cursor: Any, statement: str, *_: Any) -> None:
        log.add(statement, time.perf_counter() - started.pop(id(cursor), time.perf_counter()))

    sa.event.listen(database.engine, "before_cursor_execute", before)
    sa.event.listen(database.engine, "after_cursor_execute", after)
    try:
        yield log
    finally:
        sa.event.remove(database.engine, "before_cursor_execute", before)
        sa.event.remove(database.engine, "after_cursor_execute", after)


@contextmanager
def shop_database(url: str, folder: Path, modules: Sequence[str] = ("shop",)) -> Iterator[Registry]:
    """A fresh database with ``modules`` (the shop) installed: a schema on PostgreSQL, a file
    on SQLite."""
    schema = None
    admin = None
    if url.startswith("postgresql"):
        schema = f"flows_{uuid.uuid4().hex[:10]}"
        admin = Database(url)
        with admin.cursor() as cr:
            cr.execute(sql(f"CREATE SCHEMA {schema}"))
        database = Database(url, schema=schema)
    else:
        database = Database(f"sqlite:///{(folder / f'flows-{uuid.uuid4().hex[:8]}.db').as_posix()}")
    try:
        registry = Loader(database, data_dir=folder / "data").init(list(modules))
        with registry.environment() as env:  # emails go nowhere: the flows time the app
            env["sys.config"].set_param("mail.transport", "none")
        yield registry
    finally:
        database.dispose()
        if admin is not None:
            with admin.cursor() as cr:
                cr.execute(sql(f"DROP SCHEMA {schema} CASCADE"))
            admin.dispose()


def populate(registry: Registry, orders: int = ORDERS, seed: int = 7) -> list[int]:
    """``orders`` draft orders of 200 customers, 1 to 5 lines each; returns their ids."""
    rng = random.Random(seed)
    with registry.environment() as env:
        country = env["locale.country"].search([("code", "=", "FR")], limit=1)
        customers = env["contact.contact"].create(
            [{"name": f"Customer {i:04d}", "email": f"c{i}@example.com", "city": "Lyon",
              "country_id": country.id} for i in range(200)]
        )  # fmt: skip
        ids: list[int] = []
        for start in range(0, orders, 1000):
            batch = [
                {
                    "customer_id": customers[rng.randrange(len(customers))].id,
                    "line_ids": [
                        Command.create({"product": f"Item {rng.randrange(500)}",
                                        "quantity": rng.randint(1, 9),
                                        "price": round(rng.uniform(1, 90), 2)})
                        for _ in range(rng.randint(1, 5))
                    ],
                }
                for _ in range(min(1000, orders - start))
            ]  # fmt: skip
            ids += env["shop.order"].create(batch).ids
        return ids


def user_env(cr: Any) -> Environment:
    """The admin user (not superuser: access rules are checked, as in the client)."""
    admin = Environment(cr, SUPERUSER_ID, {}, su=True).ref("base.user_admin")
    return Environment(cr, admin.id, {"lang": "en_US", "tz": "UTC"})


def import_rows(count: int = IMPORT_ROWS) -> list[list[Any]]:
    return [[f"Imported {i}", f"i{i}@example.com", "France", "Lyon"] for i in range(count)]


Flow = Callable[[Environment], object]


def flows(order_ids: list[int]) -> dict[str, Flow]:
    """The timed flows (each gets a fresh environment with a cold cache)."""
    drafts = order_ids[:CONFIRM]

    def list_load(limit: int) -> Flow:
        return lambda env: env["shop.order"].search_read_spec(LIST_SPEC, [], 0, limit)

    def form_load(env: Environment) -> object:
        orders = env["shop.order"]
        orders.get_views([[None, "form"], [None, "search"]])
        for order_id in order_ids[100:200]:
            orders.browse(order_id).read_spec(FORM_SPEC)
            env.invalidate_all()
        return None

    def dashboards(env: Environment) -> object:
        orders = env["shop.order"]
        orders.read_group([], ["state"], ["__count", "amount_total:sum"])
        orders.read_group([], ["customer_id"], ["__count", "amount_total:sum"])
        return orders.read_group([], ["date:month"], ["__count", "amount_total:sum"])

    return {
        "list load: 80 orders": list_load(80),
        "list load: 1,000 orders": list_load(1000),
        "list load: 10,000 orders": list_load(10000),
        "form load: 100 orders with lines": form_load,
        f"confirm {len(drafts):,} orders (email + PDF queued)": (
            lambda env: env["shop.order"].browse(drafts).action_confirm()
        ),
        f"dashboards: 3 read_group over {len(order_ids):,} orders": dashboards,
        f"import {IMPORT_ROWS:,} contacts": (
            lambda env: env["contact.contact"].load(
                ["name", "email", "country_id", "city"], import_rows()
            )
        ),
    }
