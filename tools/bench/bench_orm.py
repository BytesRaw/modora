# SPDX-License-Identifier: Apache-2.0
"""Modora ORM baselines: create / read / write / compute on 10k records (PLAN P2.12).

Every case is also reported relative to a SQLAlchemy Core reference measured in the same run
("Core reference"), so a baseline recorded on one machine can be compared on another:
``run.py --compare`` checks these ratios for the ``orm``/``pgorm`` suites.
"""

from __future__ import annotations

import gc
import os
import time
import uuid
from collections.abc import Callable

import sqlalchemy as sa
from bench_core import report, suite

from modora import api, fields, models
from modora.db import Database
from modora.orm import Environment, Registry
from modora.tools import sql

N = int(os.environ.get("MODORA_BENCH_ORM_ROWS", "10000"))
REPEAT = int(os.environ.get("MODORA_BENCH_ORM_REPEAT", "3"))  # best of REPEAT fresh runs
REFERENCE = "Core reference: insert + select rows"


class Customer(models.Model):
    _name = "bench.customer"
    _order = "name, id"

    name = fields.Char(required=True)
    city = fields.Char()


class Order(models.Model):
    _name = "bench.order"

    name = fields.Char(required=True)
    customer_id = fields.Many2one("bench.customer", required=True, ondelete="restrict")
    state = fields.Selection([("draft", "Draft"), ("done", "Done")], default="draft")
    line_ids = fields.One2many("bench.line", "order_id")
    amount_total = fields.Float(compute="_compute_total", store=True)

    @api.depends("line_ids.subtotal")
    def _compute_total(self) -> None:
        for order in self:
            order.amount_total = sum(order.line_ids.mapped("subtotal"))


class Line(models.Model):
    _name = "bench.line"

    order_id = fields.Many2one("bench.order", required=True, ondelete="cascade", index=True)
    quantity = fields.Float(default=1)
    price = fields.Float()
    subtotal = fields.Float(compute="_compute_subtotal", store=True)

    @api.depends("quantity", "price")
    def _compute_subtotal(self) -> None:
        for line in self:
            line.subtotal = line.quantity * line.price


def _time(fn: Callable[[], object]) -> float:
    # A full collection costs tens of milliseconds and runs in whichever case crosses the
    # threshold first: every run of a version allocates alike, so it lands in the same case each
    # round, and moves to another case when unrelated code allocates more or less. Starting each
    # case from a collected heap makes a case pay only for its own garbage.
    gc.collect()
    start = time.perf_counter()
    fn()
    return time.perf_counter() - start


def bench_orm(url: str, suite_name: str) -> None:
    suite(suite_name)
    print(f"{suite_name}: Modora ORM, {N} records ({url.split(':', 1)[0]})")
    schema = None
    admin = None
    if url.startswith("postgresql"):
        schema = f"bench_{uuid.uuid4().hex[:10]}"
        admin = Database(url)
        with admin.cursor() as cr:
            cr.execute(sql(f"CREATE SCHEMA {schema}"))
    best: dict[str, tuple[float, int | None]] = {}

    def record(label: str, seconds: float, per: int | None = None) -> None:
        if label not in best or seconds < best[label][0]:
            best[label] = (seconds, per)

    try:
        for _ in range(REPEAT):
            database = Database(url, schema=schema)
            try:
                _run(database, record)
            finally:
                with database.cursor() as cr:
                    for table in ("bench_line", "bench_order", "bench_customer"):
                        cr.execute(sql(f"DROP TABLE IF EXISTS {table}"))
                database.dispose()
    finally:
        if admin is not None:
            with admin.cursor() as cr:
                cr.execute(sql(f"DROP SCHEMA {schema} CASCADE"))
            admin.dispose()
    for label, (seconds, per) in best.items():
        report(label, seconds, per)


def _run(database: Database, report: Callable[..., None]) -> None:
    registry = Registry(database, [Customer, Order, Line])
    registry.sync_schema()

    # reference: the same amount of work with plain SQLAlchemy Core
    table = registry["bench.customer"]._sa_table

    def core_reference() -> None:
        with database.engine.begin() as conn:
            conn.execute(sa.insert(table), [{"name": f"ref {i}", "city": "x"} for i in range(N)])
            conn.execute(sa.select(table)).all()
            conn.execute(sa.delete(table))

    report(REFERENCE, _time(core_reference), N)

    with registry.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        customers = env["bench.customer"].create(
            [{"name": f"C{i % 500}", "city": "Riyadh"} for i in range(500)]
        )
        cids = customers.ids

        def create_orders() -> object:
            orders = env["bench.order"].create(
                [{"name": f"SO{i}", "customer_id": cids[i % 500]} for i in range(N)]
            )
            env.flush_all()
            return orders

        report(f"create {N} orders (batch)", _time(create_orders), N)
        order_ids = env["bench.order"].search([]).ids

        def create_lines() -> None:
            env["bench.line"].create(
                [{"order_id": order_ids[i], "quantity": 2, "price": 1.5} for i in range(N)]
            )
            env.flush_all()  # computes subtotal and amount_total

        report(f"create {N} lines + compute subtotal/total", _time(create_lines), N)

        def read_cold() -> object:
            env.invalidate_all()
            return (
                env["bench.order"].search([]).read(["name", "state", "customer_id", "amount_total"])
            )

        report(f"search + read {N} orders (cold cache)", _time(read_cold), N)

        def mapped_cold() -> object:
            env.invalidate_all()
            return env["bench.order"].search([]).mapped("customer_id.name")

        report(f"search + mapped('customer_id.name') {N} (cold)", _time(mapped_cold), N)

        def loop_access() -> float:
            env.invalidate_all()
            orders = env["bench.order"].search([])
            return sum(order.amount_total for order in orders)

        report(f"loop: sum(order.amount_total) {N} (cold)", _time(loop_access), N)

        def write_all() -> None:
            env["bench.order"].browse(order_ids).write({"state": "done"})
            env.flush_all()

        report(f"write {N} orders + flush", _time(write_all), N)

        def recompute() -> None:
            lines = env["bench.line"].search([])
            lines.write({"price": 3.0})
            env.flush_all()  # subtotal x N, amount_total x N

        report(f"write price on {N} lines + recompute chain", _time(recompute), N)

        def group() -> object:
            return env["bench.order"].read_group([], ["customer_id"], ["amount_total:sum"])

        report("read_group by customer (500 groups)", _time(group))

        def unlink_all() -> None:
            env["bench.order"].search([]).unlink()

        report(f"unlink {N} orders (cascade lines)", _time(unlink_all), N)
