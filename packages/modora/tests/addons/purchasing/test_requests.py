# SPDX-License-Identifier: Apache-2.0
"""P29.1: several suppliers are asked, their answers compared, and one order or two follow."""

from __future__ import annotations

import pytest

from modora.exceptions import AccessError, UserError
from modora.orm import Command
from modora.tests import assert_query_count


def sent(request):
    """The orders, as the suppliers were given."""
    return request.order_ids.sorted("id")


def cells(request):
    """``[[(what each supplier offers, in the company's money, chosen)]]``, by row."""
    return [[(c["total"] or c["kind"], c["picked"] or c["ordered"]) for c in row["cells"]]
            for row in request.comparison["rows"]]  # fmt: skip


@pytest.fixture
def three(asked, answer, shop):
    answer(shop.north, (5, 10), (70, 3))
    answer(shop.south, (4.5, 20), (80, 20))
    sent(asked)[2].write({"currency_id": shop.euro.id})
    answer(shop.west, (2.4, 30), None)  # 4.80 in dollars, and no toner
    asked.invalidate_recordset()
    return asked


def test_three_answers_become_two_orders(own, three, shop):
    assert sent(three).mapped("state") == ["answered"] * 3
    assert cells(three) == [
        [("$500.00", False), ("$450.00", False), ("$480.00", False)],
        [("$140.00", False), ("$160.00", False), ("refused", False)],
    ]
    table = three.comparison
    assert [s["name"] for s in table["suppliers"]] == [
        "North Paper",
        "South Supplies",
        "West Papier",
    ]
    assert [s["offers"] for s in table["suppliers"]] == ["2 of 2", "2 of 2", "1 of 2"]
    assert table["rows"][0]["cells"][2]["price"] == "€2.40"
    assert [c.get("cheapest", False) for c in table["rows"][0]["cells"]] == [False, True, False]
    assert [c.get("fastest", False) for c in table["rows"][0]["cells"]] == [True, False, False]

    with pytest.raises(UserError, match="Choose the answers"):
        three.action_order()
    three.action_pick_best("cheapest")
    assert cells(three)[0][1] == ("$450.00", True) and cells(three)[1][0] == ("$140.00", True)
    assert three.comparison["picked"] == "2 of 2 chosen, $590.00"
    three.action_order()
    north, south, _west = sent(three)
    assert sent(three).mapped("state") == ["ordered", "ordered", "unchosen"]
    assert (north.total, south.total) == (140, 450)
    assert north.line_ids.mapped("left_out") == [True, False]
    assert three.state == "done"
    # what they asked is remembered, with the days
    rows = own["catalog.supplier"].search([])
    assert {(r.contact_id.name, r.product_id.name, r.price, r.days) for r in rows} == {
        ("North Paper", "Toner", 70, 3), ("South Supplies", "Paper", 4.5, 20)}  # fmt: skip


def test_three_answers_become_one_order(three):
    three.action_pick_best("single")
    three.action_order()
    assert sent(three).mapped("state") == ["unchosen", "ordered", "unchosen"]
    assert sent(three)[1].total == 610 and three.state == "done"


def test_the_fastest_and_by_hand(three):
    three.action_pick_best("fastest")
    assert [c[1] for c in cells(three)[0]] == [True, False, False]
    west = sent(three)[2].line_ids
    three.action_pick(west[0].id)
    assert [c[1] for c in cells(three)[0]] == [False, False, True]
    assert [c[1] for c in cells(three)[1]] == [True, False, False], "the other row stays"
    with pytest.raises(UserError, match="cannot be chosen"):
        three.action_pick(west[1].id)  # they do not have it
    three.action_pick(west[0].id, False)
    assert not any(c[1] for c in cells(three)[0])
    # one row now, the other later
    three.action_order()
    assert sent(three)[0].state == "ordered" and three.state == "asked"
    with pytest.raises(UserError, match="cannot be chosen"):
        three.action_pick(sent(three)[0].line_ids[1].id)
    three.action_pick(west[0].id)
    three.action_order()
    assert sent(three).mapped("state") == ["ordered", "unchosen", "ordered"]


def test_ordering_one_answer_alone(three):
    order = sent(three)[0]
    order.action_order()
    assert order.total == 640 and three.state == "done"
    three.action_reopen()
    assert sent(three).mapped("state") == ["ordered", "answered", "answered"]


def test_remembered_prices_come_back(own, env, three, shop):
    three.action_pick_best("cheapest")
    three.action_order()
    again = three.copy()
    again.action_make()
    table = again.comparison
    kinds = [[cell["kind"] for cell in row["cells"]] for row in table["rows"]]
    assert kinds == [["none", "remembered", "none"], ["remembered", "none", "none"]]
    south = sent(again)[1]
    assert (south.line_ids[0].price, south.line_ids[0].days) == (4.5, 20)
    assert "last price" in south.line_ids[0].price_note
    # quantities: the price from 500 holds from there on, the other below
    env["catalog.supplier"].create({"contact_id": shop.south.id, "product_id": shop.paper.id,
                                    "min_quantity": 500, "price": 4})  # fmt: skip
    order = own["purchasing.order"].create({"contact_id": shop.south.id, "line_ids": [
        Command.create({"product_id": shop.paper.id, "quantity": n}) for n in (499, 500)]})  # fmt: skip
    assert order.line_ids.mapped("price") == [4.5, 4]
    order.line_ids[1].write({"price": 3.9, "discount": 10})
    order.action_order()
    rows = env["catalog.supplier"].search(
        [("product_id", "=", shop.paper.id)], order="min_quantity"
    )
    assert rows.mapped("price") == [4.5, 3.51]


def test_prices_follow_units_and_currencies(own, env, shop):
    unit = shop.paper.unit_id
    box = env["catalog.unit"].create({"name": "Box of 5", "base_id": unit._root().id, "factor": 5})
    env["catalog.supplier"].create({"contact_id": shop.west.id, "product_id": shop.paper.id,
                                    "price": 2, "currency_id": shop.euro.id, "days": 7})  # fmt: skip
    order = own["purchasing.order"].create({"contact_id": shop.west.id, "line_ids": [
        Command.create({"product_id": shop.paper.id, "quantity": 3, "unit_id": box.id})]})  # fmt: skip
    assert (order.line_ids.price, order.line_ids.days) == (20, 7)  # 5 at €2 = $20
    order.currency_id = shop.euro
    assert order.line_ids.price == 10
    order.line_ids.price = 9
    order.action_order()
    row = env["catalog.supplier"].search([("contact_id", "=", shop.west.id)])
    assert (row.price, row.currency_id) == (1.8, shop.euro)
    assert order.spent == 54, "in dollars"
    later = own["purchasing.order"].create({"contact_id": shop.west.id})
    assert later.currency_id == shop.euro, "what they were paid in the last time"


def test_what_is_needed_changes(asked, answer, shop):
    order = answer(shop.north, (5, 10), (70, 3))
    with pytest.raises(UserError, match="Use “Change”"):
        asked.line_ids[0].write({"quantity": 200})
    asked.action_change()
    asked.line_ids[0].write({"quantity": 200})
    asked.write({"line_ids": [Command.delete(asked.line_ids[1].id),
                              Command.create({"description": "Two chairs, black"})]})  # fmt: skip
    asked.action_make()
    assert len(sent(asked)) == 3
    assert order.line_ids.mapped("quantity") == [200, 1]
    assert order.line_ids[0].price == 5, "what was answered stays"
    assert order.line_ids[1].label == "Two chairs, black"


def test_who_sees_requests(env, own, asked, shop):
    assert env["purchasing.request"].search([]) == asked
    other = env["auth.user"].create({"name": "Cal", "login": "cal", "group_ids": [
        Command.set([env.ref("purchasing.group_own").id])]})  # fmt: skip
    seen = env(user=other.id, su=False)
    assert not seen["purchasing.request"].search([]) and not seen["purchasing.order"].search([])
    with pytest.raises(AccessError):
        asked.with_user(other).action_pick_best()
    with pytest.raises(AccessError):
        own["catalog.supplier"].create({"contact_id": shop.north.id, "product_id": shop.paper.id})
    with pytest.raises(UserError, match="follow from its buttons"):
        sent(asked)[0].write({"state": "ordered"})


def test_the_queries_of_the_comparison(env, own, three, shop):
    """As many for a hundred lines as for two."""
    more = three.copy({"line_ids": [
        Command.create({"product_id": product.id, "quantity": n + 1})
        for n in range(20) for product in (shop.paper, shop.toner)
    ]})  # fmt: skip
    more.action_make()
    for request, count in ((three, 12), (more, 10)):  # one of three is in euros
        env.flush_all()
        env.invalidate_all()
        with assert_query_count(env.cr, count):
            assert len(request.sudo().comparison["suppliers"]) == 3
