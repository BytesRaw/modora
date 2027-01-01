# SPDX-License-Identifier: Apache-2.0
"""P28.3: targets, what was sold beside them, the dashboard; and the sample data."""

from __future__ import annotations

from datetime import date

import pytest

from modora.exceptions import ValidationError
from modora.orm import Environment
from modora.tests import assert_query_count
from modora.tools import amounts


def rows(env, model: str, by: str, *measures: str, domain=()):
    names = [f"{name}:sum" for name in measures]
    found = env[model].read_group(list(domain), [by], names)
    return {row[by]: tuple(round(row[name] or 0, 2) for name in names) for row in found}


def test_what_was_sold_beside_the_targets(env, quote, people, shop):
    day = date(2026, 5, 11)
    env["sales.target"].create([
        {"user_id": people.anna.id, "period": "quarter", "date_start": day, "amount": 3000},
        {"team_id": people.team.id, "date_start": day, "amount": 5000},
    ])  # fmt: skip
    for user, count in ((people.anna, 1), (people.carla, 3)):
        order = quote((shop.desk, count), user_id=user.id, team_id=people.team.id)
        order._put({"state": "confirmed", "date_confirmed": day})
    quote(user_id=people.anna.id)  # a quotation is not sold
    env.flush_all()
    may = [("date", ">=", "2026-05-01"), ("date", "<", "2026-06-01")]
    assert rows(env, "sales.performance", "user_id", "revenue", "target", "team_target",
                domain=may) == {
        people.anna.id: (400, 1000, 0), people.carla.id: (1200, 0, 0), None: (0, 0, 5000),
    }  # fmt: skip
    own = env(user=people.anna.id, su=False)
    assert set(rows(own, "sales.performance", "user_id", "revenue")) == {people.anna.id}
    with pytest.raises(ValidationError, match="another target for 2026-06"):
        env["sales.target"].create(
            {"user_id": people.anna.id, "date_start": date(2026, 6, 3), "amount": 1}
        )


def test_an_order_that_changes_is_counted_as_it_is(env, quote):
    order = quote()
    lines = env["sales.order.line"]
    sold = [("sold", "=", True)]
    order.action_confirm()
    env.flush_all()
    assert rows(env, "sales.order.line", "order_id", "revenue", domain=sold) == {order.id: (880,)}
    order.action_revise()
    env.flush_all()
    assert not lines.search_count(sold)


def test_the_dashboard_answers(env, quote, people):
    order = quote(user_id=people.anna.id)
    order.action_confirm()
    env.flush_all()
    assert (order.revenue, order.company_margin) == (880, 350)

    def tiles(user) -> list[str]:
        views = env(user=user.id, su=False)["sales.order"].get_views([[None, "dashboard"]])
        arch = views["views"]["dashboard"]["arch"]
        return [child["attrs"]["name"] for child in arch["children"]]

    env["auth.user"].browse(people.dora.id).group_ids = [
        ("link", env.ref("catalog.group_products").id, 0)
    ]
    assert len(tiles(people.dora)) == 10
    assert "margin" not in tiles(people.anna), "who may not see costs has no tile of margins"


def test_the_first_groups_are_not_counted(env, quote, shop):
    for contact in (shop.alice, shop.bob):
        quote(contact_id=contact.id)
    env.flush_all()
    by = {"order": "revenue:sum desc", "limit": 1}
    orders = env["sales.order"]
    with assert_query_count(env, 1):
        first = orders.read_group_spec([], ["state"], ["revenue:sum"], count=False, **by)
    assert len(first["groups"]) == 1
    everyone = orders.read_group_spec([], ["contact_id"], ["revenue:sum"], **by)
    assert everyone["length"] == 2


def test_the_sample_data(install_modules):
    with install_modules("crm_sales", with_demo=True) as registry, registry.cursor() as cr:
        env = Environment(cr, 1, {"lang": "en_US"}, su=True)
        orders = env["sales.order"].search([])
        assert set(orders.mapped("state")) == {
            "draft", "sent", "confirmed", "declined", "cancelled",
        }  # fmt: skip
        assert orders.filtered("is_expired") and orders.filtered("margin")
        assert {"nothing", "part", "all"} <= set(orders.mapped("delivery_state"))
        offices = env.ref("sales.order_offices")
        assert offices._section_total(offices.line_ids[0]) > 0
        assert offices._print()[0].startswith(b"%PDF")
        demo = env(user=env.ref("base.user_demo").id, su=False)
        theirs = orders.filtered(lambda order: "Harbour" not in order.company_id.name)
        assert demo["sales.order"].search_count([]) == len(theirs) < len(orders)
        signature = env["sales.signature"].search([])
        assert len(signature) == 1 and signature._is_intact()
        assert signature.total == signature.order_id.total and signature.order_id.is_signed
        changed = env.ref("sales.order_changed")
        assert (changed.version, changed.state) == (2, "sent")
        assert changed.version_ids.total < changed.total
        waiting = env.ref("sales.order_waiting")
        assert (waiting.state, waiting.approval_state) == ("draft", "waiting")
        asked = env["approval.request"].search([])
        assert asked.requester_id == env.ref("base.user_demo")
        assert asked.waits_for == env.ref("base.user_admin").name
        assert waiting.custom_deposit == amounts.multiply(waiting.total, 0.3)
        money = {order.company_id.name: order.currency_id.name for order in orders}
        assert money == {
            "My Company": "USD", "North Branch": "USD", "South Branch": "USD",
            "Harbour Trading": "EUR", "Harbour Jeddah": "SAR",
        }  # fmt: skip
        worth = {deal.name: (deal.kind, deal.value)
                 for deal in env["crm.deal"].search([("order_ids", "!=", False)])}  # fmt: skip
        assert worth == {
            "Meeting room": ("open", 3191.8), "Sample room": ("won", 5153.0),
            "Office move": ("lost", 7500.0),
        }  # fmt: skip
