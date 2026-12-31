# SPDX-License-Identifier: Apache-2.0
"""Purchases ask for approval, from the comparison too, and suppliers do not see it."""

from __future__ import annotations

import pytest

from modora.exceptions import UserError
from modora.orm import Command


@pytest.fixture
def boss(env, shop):
    user = env["auth.user"].create({"name": "Max", "login": "max", "group_ids": [
        Command.set([env.ref("base.group_user").id])]})  # fmt: skip
    env["approval.rule"].create({
        "name": "Office over 400", "model": "purchasing.order", "amount_from": 400,
        "category_ids": [Command.set([shop.office.id])], "user_ids": [Command.set([user.id])],
    })  # fmt: skip
    return user


def test_the_order_that_waits_goes_out_with_the_approval(env, asked, answer, shop, boss):
    north, south = answer(shop.north, (5, 10), (70, 3)), answer(shop.south, (4.5, 20), (80, 20))
    asked.action_pick_best("cheapest")
    asked.action_order()
    assert (north.state, south.state) == ("ordered", "answered"), "140 pass, 450 wait"
    assert south.approval_state == "waiting" and asked.state == "asked"
    column = asked.comparison["suppliers"]
    assert "Waits for Max" in [c["note"] for c in column]
    with pytest.raises(UserError, match="waits for approval"):
        south.line_ids[0].write({"price": 4})
    request = env["approval.request"].search([("res_id", "=", south.id)])
    assert (request.amount, request.kind) == (450, "Purchase order")
    request.with_user(boss).action_approve()
    assert south.state == "ordered" and asked.state == "done"
    rows = env["catalog.supplier"].search([("contact_id", "=", shop.south.id)])
    assert rows.price == 4.5
    # another price is another order to approve; a lower amount than the limit is not
    south.action_revise()
    south.line_ids[0].write({"price": 4.6})
    south.action_order()
    assert south.state != "ordered" and south.approval_state == "waiting"
    south.action_approval_take_back()
    south.line_ids[0].write({"quantity": 10})
    south.action_order()
    assert south.state == "ordered"
