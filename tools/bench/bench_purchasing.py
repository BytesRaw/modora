# SPDX-License-Identifier: Apache-2.0
"""Purchasing at scale on PostgreSQL (PLAN P29.3): 1,000,000 lines on 250,000 orders of three
years, one in fifty still to come. Measured and limited like ``bench_sales``.
``MODORA_BENCH_PURCHASING_LINES`` makes a smaller run (targets still apply).
"""

from __future__ import annotations

import os
import tempfile
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import flows as reference
import sqlalchemy as sa
from bench_core import suite
from bench_crm import _copy, _mixed, _pick
from bench_sales import measure

from modora.orm import SUPERUSER_ID, Command, Environment
from modora.tools import sql

LINES = int(os.environ.get("MODORA_BENCH_PURCHASING_LINES", "1000000"))
PER_ORDER = 4
ORDERS = LINES // PER_ORDER
SUPPLIERS = 1_000
PRODUCTS = 2_000
CATEGORIES = 20
BUYERS = 20
TEAMS = 4
DAYS = 3 * 365


def bench_purchasing(url: str, suite_name: str) -> None:
    suite(suite_name)
    print(f"{suite_name}: {ORDERS:,} orders, {LINES:,} lines")
    with (
        tempfile.TemporaryDirectory(prefix="modora-purchasing-") as folder,
        reference.shop_database(url, Path(folder), ["purchasing"]) as registry,
    ):
        start = time.perf_counter()
        populate(registry)
        print(f"{suite_name}: filled in {time.perf_counter() - start:.0f} s")
        measure(registry, screens, "b1")


def populate(registry: Any) -> None:
    """The people through the ORM, the many rows by copying one that the ORM made."""
    with registry.cursor() as cr:
        env = Environment(cr, SUPERUSER_ID, {}, su=True)
        groups = [Command.set([env.ref("purchasing.group_all").id])]
        buyers = env["auth.user"].create([
            {"name": f"Buyer {i}", "login": f"b{i}", "group_ids": groups} for i in range(BUYERS)
        ])  # fmt: skip
        size = BUYERS // TEAMS
        teams = env["org.team"].create([
            {"name": f"Buying {i}", "member_ids": [
                Command.create({"user_id": user}) for user in buyers.ids[i * size : (i + 1) * size]
            ]} for i in range(TEAMS)
        ])  # fmt: skip
        categories = env["catalog.category"].create(
            [{"name": f"Category {i}"} for i in range(CATEGORIES)]
        )
        contact = env["contact.contact"].create({"name": "Supplier 0"})
        product = env["catalog.product"].create({"name": "Product 0", "cost": 60})
        order = env["purchasing.order"].create({
            "contact_id": contact.id, "user_id": buyers.ids[0], "state": "ordered",
            "line_ids": [Command.create({"product_id": product.id, "price": 60, "days": 5})],
        })  # fmt: skip
        env.flush_all()
        first = {"contact": contact.id, "product": product.id, "order": order.id}
        _copy(cr, env["contact.contact"]._sa_table, contact.id, SUPPLIERS, lambda n, _t: {
            "name": sa.func.concat("Supplier ", n),
        })  # fmt: skip
        _copy(cr, env["catalog.product"]._sa_table, product.id, PRODUCTS, lambda n, _t: {
            "name": sa.func.concat("Product ", n),
            "category_id": _pick(categories.ids, n % CATEGORIES),
        })  # fmt: skip

        def of_order(n: Any) -> dict[str, Any]:
            """What order ``n`` and its lines have in common."""
            buyer = _mixed(n, 6) % BUYERS
            day = sa.cast(sa.func.now(), sa.Date) - sa.cast(
                (ORDERS - n) * DAYS / ORDERS, sa.Integer
            )
            return {
                "contact_id": first["contact"] + 1 + _mixed(n, 7) % SUPPLIERS,
                "user_id": _pick(buyers.ids, buyer), "team_id": _pick(teams.ids, buyer // size),
                "day": sa.cast(day, sa.Date), "ordered": _mixed(n, 2) % 10 > 0,
                "open": n > ORDERS * 49 // 50,
            }  # fmt: skip

        def order_row(n: Any, _table: Any) -> dict[str, Any]:
            own = of_order(n)
            amount = 100 + _mixed(n, 5) % 10_000
            waits = sa.and_(own["ordered"], own["open"])
            return {
                "name": sa.func.concat("P", sa.func.lpad(sa.cast(n, sa.Text), 7, "0")),
                "contact_id": own["contact_id"], "user_id": own["user_id"],
                "team_id": own["team_id"], "date": own["day"],
                "state": sa.case((own["ordered"], "ordered"), else_="asked"),
                "date_ordered": sa.case((own["ordered"], own["day"]), else_=None),
                "due_date": sa.case((waits, own["day"] + 10), else_=None),
                "receipt_state": sa.case((own["open"], "nothing"), else_="all"),
                "untaxed": amount, "total": amount, "spent": amount,
            }  # fmt: skip

        def line_row(n: Any, _table: Any) -> dict[str, Any]:
            of = (n - 1) // PER_ORDER + 1
            own = of_order(of)
            amount, item = 10 + _mixed(n, 5) % 2_500, 1 + _mixed(n, 8) % PRODUCTS
            waits = sa.and_(own["ordered"], own["open"])
            return {
                "order_id": first["order"] + of, "contact_id": own["contact_id"],
                "user_id": own["user_id"], "team_id": own["team_id"], "ordered": own["ordered"],
                "date": sa.case((own["ordered"], own["day"]), else_=None),
                "product_id": first["product"] + item,
                "category_id": _pick(categories.ids, item % CATEGORIES),
                "quantity": 1 + _mixed(n, 9) % 9, "untaxed": amount, "total": amount,
                "quantity_missing": sa.case((waits, 1), else_=0), "waiting": waits,
                "expected_date": sa.case((own["ordered"], own["day"] + 10), else_=None),
                "days_late": _mixed(n, 4) % 5, "spent": amount,
            }  # fmt: skip

        _copy(cr, env["purchasing.order"]._sa_table, order.id, ORDERS, order_row)
        _copy(cr, env["purchasing.order.line"]._sa_table, order.line_ids.id, LINES, line_row)
        cr.commit()
    with registry.database.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        for name in ("contact_contact", "catalog_product", "purchasing_order",
                     "purchasing_order_line"):  # fmt: skip
            conn.execute(sql(f"VACUUM ANALYZE {name}"))


def screens(env: Any) -> list[tuple[str, float, list[Callable[[], Any]]]]:
    """``(name, target in ms, its requests)``, as the web client sends them."""
    line, order, request = (
        env[f"purchasing.{name}"] for name in ("order.line", "order", "request")
    )
    today = datetime.now().date()
    month = today.replace(day=1)
    before = (month - timedelta(days=1)).replace(day=1)
    ran = {
        "period": [str(month), str(today)],
        "previous": [str(before), str(before + (today - month))],
    }
    year = str(month.replace(year=month.year - 1))
    ordered, bought = [("state", "=", "ordered")], [("ordered", "=", True), ("date", ">=", year)]
    named: dict[str, Any] = {"fields": {"display_name": {}}}
    row = {"name": {}, "contact_id": named, "due_date": {}, "receipt_state": {}, "display_name": {}}
    ranked: dict[str, Any] = {"limit": 6, "order": "spent:sum desc", "count": False}
    return [
        ("overview", 1_000, [
            lambda: order.aggregate_spec("spent:sum", ordered, date="date_ordered", **ran),
            lambda: order.aggregate_spec("__count", ordered, date="date_ordered", **ran),
            lambda: order.aggregate_spec("__count", [("is_late", "=", True)]),
            lambda: order.aggregate_spec("__count", [("state", "=", "asked")]),
            lambda: order.read_group_spec([*ordered, ("date_ordered", ">=", year)],
                                          ["date_ordered:month"], ["__count", "spent:sum"],
                                          limit=20_000),
            lambda: line.read_group_spec(bought, ["contact_id"],
                                         ["__count", "spent:sum", "days_late:avg"], **ranked),
            lambda: line.read_group_spec(bought, ["category_id"], ["__count", "spent:sum"],
                                         **ranked),
            lambda: line.read_group_spec(bought, ["product_id"],
                                         ["__count", "spent:sum", "quantity:sum"], **ranked),
            lambda: order.search_read_spec(row, domain=[("due_date", "!=", False)], limit=6,
                                           order="due_date, id", count_limit=0),
            lambda: request.search_read_spec({"name": {}, "answers": {}},
                                             domain=[("state", "=", "asked")], limit=6,
                                             order="answer_until, id", count_limit=0),
        ]),
        ("orders: first page", 100, [
            lambda: order.search_read_spec(
                {**row, "date": {}, "user_id": named, "state": {}, "total": {}}, domain=ordered,
                limit=80, count_limit=10_001),
        ]),
        ("still to come: first page", 100, [
            lambda: line.search_read_spec(
                {"expected_date": {}, "is_late": {}, "order_id": named, "contact_id": named,
                 "product_id": named, "quantity_missing": {}},
                domain=[("waiting", "=", True)], limit=80, order="expected_date, id",
                count_limit=10_001),
        ]),
    ]  # fmt: skip
