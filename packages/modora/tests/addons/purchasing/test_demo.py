# SPDX-License-Identifier: Apache-2.0
"""The demo data: answers to compare, a late order, and what the demo user sees of it."""

from __future__ import annotations

import pytest

from modora.exceptions import UserError
from modora.orm import Environment


@pytest.fixture(scope="module")
def demo(install_modules):
    with install_modules("purchasing", with_demo=True) as registry:
        yield registry


@pytest.fixture
def env(demo):
    with demo.cursor() as cr:
        root = Environment(cr, 1, {"lang": "en_US"}, su=True)
        user = root.ref("base.user_demo")
        yield Environment(cr, user.id, {"lang": "en_US", "uid": user.id})
        cr.rollback()


def test_three_answers_become_two_orders(env):
    request = env["purchasing.request"].search([("subject", "=", "New meeting rooms")])
    assert (request.state, request.answers) == ("asked", "3 of 3")
    assert not request.somebody_to_ask
    request.action_pick_best("cheapest")
    chosen = {
        row["label"]: supplier["name"]
        for row in request.comparison["rows"]
        for cell, supplier in zip(row["cells"], request.comparison["suppliers"], strict=True)
        if cell["picked"]
    }
    assert chosen == {
        "Office chair": "Atlas Furniture", "Standing desk": "Cedar & Stone",
        "Desk lamp": "Nordlicht Papier",
    }  # fmt: skip
    request.action_pick_best("single")
    assert request.comparison["picked"].startswith("3 of 3 chosen")


def test_what_is_late_and_what_waits(env):
    orders = env["purchasing.order"]
    late = orders.search([("is_late", "=", True)])
    assert late and all(order.receipt_state != "all" for order in late)
    assert orders.search([("state", "=", "ordered"), ("receipt_state", "=", "part")])
    # the demo rule asks the administrator from 5,000: for one already
    waiting = env.ref("purchasing.order_waiting")
    assert (waiting.state, waiting.approval_state) == ("draft", "waiting")
    order = orders.create({"contact_id": late[0].contact_id.id, "line_ids": [
        ("create", 0, {"product_id": late[0].line_ids[0].product_id.id, "quantity": 90,
                       "price": 100})]})  # fmt: skip
    order.action_order()
    assert (order.state, order.approval_state) == ("draft", "waiting")
    request = env["approval.request"].search([("res_id", "=", order.id)])
    with pytest.raises(UserError, match="Nobody approves their own"):
        request.action_approve()
