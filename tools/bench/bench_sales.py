# SPDX-License-Identifier: Apache-2.0
"""Sales at scale on PostgreSQL (PLAN P28.3): 1,000,000 lines on 250,000 orders of three years,
nine tenths of them confirmed.

The overview is the requests the web client sends for its tiles, one after the other (a browser
sends them together), for somebody who may see all orders. A case above its target is named; one
above ``LIMIT`` times it fails the suite, as in ``bench_crm``. ``MODORA_BENCH_SALES_LINES``
makes a smaller run (targets still apply).
"""

from __future__ import annotations

import os
import tempfile
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

import flows as reference
import sqlalchemy as sa
from bench_core import report, suite
from bench_crm import _copy, _mixed, _pick

from modora.addons.base.models.sys_session import user_credential
from modora.orm import SUPERUSER_ID, Command, Environment
from modora.tools import sql

LINES = int(os.environ.get("MODORA_BENCH_SALES_LINES", "1000000"))
PER_ORDER = 4
ORDERS = LINES // PER_ORDER
CUSTOMERS = max(ORDERS // 10, 10)
PRODUCTS = 2_000
SELLERS = 50
TEAMS = 5
DAYS = 3 * 365
LIMIT = 3
"""Above this many times its target a case fails."""


def bench_sales(url: str, suite_name: str) -> None:
    suite(suite_name)
    print(f"{suite_name}: {ORDERS:,} orders, {LINES:,} lines")
    with (
        tempfile.TemporaryDirectory(prefix="modora-sales-") as folder,
        reference.shop_database(url, Path(folder), ["sales"]) as registry,
    ):
        start = time.perf_counter()
        populate(registry)
        print(f"{suite_name}: filled in {time.perf_counter() - start:.0f} s")
        measure(registry, screens, "s1")


def populate(registry: Any) -> None:
    """The people through the ORM, the many rows by copying one that the ORM made."""
    with registry.cursor() as cr:
        env = Environment(cr, SUPERUSER_ID, {}, su=True)
        groups = [
            Command.set([env.ref("sales.group_all").id, env.ref("catalog.group_products").id])
        ]
        sellers = env["auth.user"].create([
            {"name": f"Seller {i}", "login": f"s{i}", "group_ids": groups} for i in range(SELLERS)
        ])  # fmt: skip
        size = SELLERS // TEAMS
        teams = env["org.team"].create([
            {"name": f"Team {i}", "member_ids": [
                Command.create({"user_id": user}) for user in sellers.ids[i * size : (i + 1) * size]
            ]} for i in range(TEAMS)
        ])  # fmt: skip
        year = datetime.now().year
        env["sales.target"].create([
            {"user_id": user, "period": "year", "date_start": f"{at}-01-01", "amount": 1_000_000}
            for user in sellers.ids for at in (year - 1, year)
        ])  # fmt: skip
        contact = env["contact.contact"].create({"name": "Person 0"})
        product = env["catalog.product"].create({"name": "Product 0", "price": 100, "cost": 60})
        order = env["sales.order"].create({
            "contact_id": contact.id, "user_id": sellers.ids[0], "state": "confirmed",
            "line_ids": [Command.create({"product_id": product.id, "quantity": 1})],
        })  # fmt: skip
        env.flush_all()
        first = {"contact": contact.id, "product": product.id, "order": order.id}
        _copy(cr, env["contact.contact"]._sa_table, contact.id, CUSTOMERS, lambda n, _t: {
            "name": sa.func.concat("Person ", n),
        })  # fmt: skip
        _copy(cr, env["catalog.product"]._sa_table, product.id, PRODUCTS, lambda n, _t: {
            "name": sa.func.concat("Product ", n),
        })  # fmt: skip

        def of_order(n: Any) -> dict[str, Any]:
            """What order ``n`` and its lines have in common."""
            seller = _mixed(n, 6) % SELLERS
            day = sa.cast(sa.func.now(), sa.Date) - sa.cast(
                (ORDERS - n) * DAYS / ORDERS, sa.Integer
            )
            return {
                "contact_id": first["contact"] + 1 + _mixed(n, 7) % CUSTOMERS,
                "user_id": _pick(sellers.ids, seller), "team_id": _pick(teams.ids, seller // size),
                "day": sa.cast(day, sa.Date), "sold": _mixed(n, 2) % 10 > 0,
            }  # fmt: skip

        def order_row(n: Any, _table: Any) -> dict[str, Any]:
            own = of_order(n)
            amount = 100 + _mixed(n, 5) % 10_000
            return {
                "name": sa.func.concat("S", sa.func.lpad(sa.cast(n, sa.Text), 7, "0")),
                "contact_id": own["contact_id"], "user_id": own["user_id"],
                "team_id": own["team_id"], "date": own["day"],
                "valid_until": own["day"] + 30,
                "state": sa.case((own["sold"], "confirmed"), else_="sent"),
                "date_confirmed": sa.case((own["sold"], own["day"]), else_=None),
                "untaxed": amount, "total": amount, "revenue": amount,
                "margin": amount * 0.4, "company_margin": amount * 0.4,
            }  # fmt: skip

        def line_row(n: Any, _table: Any) -> dict[str, Any]:
            of = (n - 1) // PER_ORDER + 1
            own = of_order(of)
            amount = 10 + _mixed(n, 5) % 2_500
            return {
                "order_id": first["order"] + of, "contact_id": own["contact_id"],
                "user_id": own["user_id"], "team_id": own["team_id"], "sold": own["sold"],
                "date": sa.case((own["sold"], own["day"]), else_=None),
                "product_id": first["product"] + 1 + _mixed(n, 8) % PRODUCTS,
                "quantity": 1 + _mixed(n, 9) % 9, "untaxed": amount, "total": amount,
                "revenue": amount, "margin": amount * 0.4, "company_margin": amount * 0.4,
            }  # fmt: skip

        _copy(cr, env["sales.order"]._sa_table, order.id, ORDERS, order_row)
        _copy(cr, env["sales.order.line"]._sa_table, order.line_ids.id, LINES, line_row)
        cr.commit()
    with registry.database.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        for name in ("contact_contact", "catalog_product", "sales_order", "sales_order_line"):
            conn.execute(sql(f"VACUUM ANALYZE {name}"))


def measure(registry: Any, screens: Callable[[Any], list[Any]], login: str) -> None:
    """Time the ``screens`` as the user ``login`` opens them (Purchasing measures so too)."""
    above: list[str] = []
    failed: list[str] = []
    with registry.cursor() as cr:
        root = Environment(cr, SUPERUSER_ID, {}, su=True)
        seller = root["auth.user"].search([("login", "=", login)])
        env = Environment(  # the context the client sends
            cr, seller.id, {"lang": "en_US", "tz": "UTC", "uid": seller.id,
                            "allowed_company_ids": seller.company_ids.ids},
        )  # fmt: skip
        credential = user_credential(root, seller.id)

        def show(requests: list[Callable[[], Any]]) -> None:
            env.invalidate_all()  # a request finds nothing read before,
            credential.seed(root)  # but knows whose it is
            for request in requests:
                request()

        def timed(run: Callable[[], Any]) -> float:
            start = time.perf_counter()
            run()
            return time.perf_counter() - start

        for label, target, requests in screens(env):
            show(requests)  # the statements are compiled and their pages are read once
            seconds = min(timed(partial(show, requests)) for _ in range(7))
            report(f"{label} (target {target:g} ms)", seconds)
            parts = [min(timed(partial(show, [request])) for _ in range(3)) for request in requests]
            print(f"    by request: {', '.join(f'{part * 1000:.0f}' for part in parts)} ms")
            if seconds * 1000 > target:
                above.append(f"{label}: {seconds * 1000:.1f} ms, target {target:g} ms")
            if seconds * 1000 > LIMIT * target:
                failed.append(above[-1])
        cr.rollback()
    if above:
        print("above target:\n  " + "\n  ".join(above))
    if failed:
        raise SystemExit(f"above {LIMIT} times the target:\n  " + "\n  ".join(failed))


def screens(env: Any) -> list[tuple[str, float, list[Callable[[], Any]]]]:
    """``(name, target in ms, its requests)``, as the web client sends them."""
    line, order, performance = env["sales.order.line"], env["sales.order"], env["sales.performance"]
    today = datetime.now().date()
    month = today.replace(day=1)
    before = (month - timedelta(days=1)).replace(day=1)
    ran = {
        "period": [str(month), str(today)],
        "previous": [str(before), str(before + (today - month))],
    }
    year = ("date_confirmed", ">=", str(month.replace(year=month.year - 1)))
    half = [("date", ">=", str((month - timedelta(days=150)).replace(day=1)))]
    ordered = [("state", "=", "confirmed")]
    named: dict[str, Any] = {"fields": {"display_name": {}}}
    row = {"name": {}, "contact_id": named, "total": {}, "valid_until": {}, "display_name": {}}
    ranked: dict[str, Any] = {"limit": 6, "order": "revenue:sum desc", "count": False}
    return [
        ("overview", 1_000, [
            lambda: order.aggregate_spec("revenue:sum", ordered, date="date_confirmed", **ran),
            lambda: order.aggregate_spec("company_margin:sum", ordered, date="date_confirmed",
                                         **ran),
            lambda: order.aggregate_spec("__count", ordered, date="date_confirmed", **ran),
            lambda: order.aggregate_spec("__count", [("state", "in", ["draft", "sent"])]),
            lambda: order.read_group_spec([*ordered, year], ["date_confirmed:month"],
                                          ["__count", "revenue:sum"], limit=20_000),
            lambda: performance.read_group_spec(half, ["date:month"], [
                "__count", "revenue:sum", "target:sum"], limit=20_000),
            lambda: line.read_group_spec([("sold", "=", True), ("date", *year[1:])], ["product_id"], [
                "__count", "revenue:sum", "quantity:sum"], **ranked),
            lambda: order.read_group_spec([*ordered, year], ["contact_id"],
                                         ["__count", "revenue:sum"], **ranked),
            lambda: order.read_group_spec([*ordered, year], ["user_id"],
                                         ["__count", "revenue:sum"], **ranked),
            lambda: order.search_read_spec(row, domain=[("state", "=", "sent")], limit=5,
                                           order="valid_until, id", count_limit=0),
        ]),
        ("orders: first page", 100, [
            lambda: order.search_read_spec(
                {**row, "date": {}, "user_id": named, "state": {}},
                domain=[("state", "=", "confirmed")], limit=80, count_limit=10_001),
        ]),
    ]  # fmt: skip
