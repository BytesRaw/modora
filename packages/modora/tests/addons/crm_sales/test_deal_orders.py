# SPDX-License-Identifier: Apache-2.0
"""P28.4: from a deal to its order and back; P28.5: without the connection, and with it again."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from modora.exceptions import AccessError
from modora.modules import Loader
from modora.orm import Command
from modora.tests import assert_query_count


def test_the_value_follows_the_orders(shelves, order):
    deal = shelves.deal
    assert deal.value == 1000
    first = order(300)
    assert deal.value == 600
    second = order(400)
    assert (second.untaxed, deal.value) == (800, 800)  # quotations are alternatives: the latest
    second.action_mark_sent()
    assert deal.value == 800
    first.line_ids.price = 350
    deal.pipeline_id.win_on_order = False
    first.action_confirm()
    assert (deal.value, deal.kind) == (700, "open")  # what was ordered
    first.action_cancel()
    assert deal.value == 800
    deal.value_from_orders = False
    assert deal.value == 1000
    deal.write({"value_from_orders": True, "recurring_amount": 10})
    assert deal.value == 920


def test_confirming_wins_the_deal(env, shelves, order, colleague):
    user, deal = colleague("sales.group_all"), shelves.deal  # no CRM
    won = deal.pipeline_id._stage("won")
    won.required_field_ids = [Command.link(env["sys.model.field"].search(
        [("model", "=", "crm.deal"), ("name", "=", "expected_close")]).id)]  # fmt: skip
    env.flush_all()
    order(300).with_user(user.id).action_confirm()
    env.invalidate_all()
    assert (deal.kind, deal.probability, deal.value) == ("won", 100, 600)
    bodies = " ".join(m["body"] for m in deal.message_fetch()["messages"])
    assert "Won by an order that Dina confirmed." in bodies


def test_a_customer_who_signs_wins_the_deal(env, shelves, order):
    quotation = order(300)
    quotation.action_mark_sent()
    link, _address = quotation._link_issue(shelves.customer)
    visit = SimpleNamespace(link=link, ip="192.0.2.1", browser="Test", values={})
    page = {**quotation._shown_values(), "name": "Carol Cedar"}
    quotation.sudo()._link_action("sign", page, visit)
    assert (quotation.state, shelves.deal.kind) == ("confirmed", "won")
    bodies = " ".join(m["body"] for m in shelves.deal.message_fetch()["messages"])
    assert "Won by an order that Carol Cedar confirmed." in bodies


def test_a_quotation_starts_with_the_deal(env, shelves, colleague):
    deal = shelves.deal
    action = env["sys.action"].load_action("crm_sales.action_new_order", deal.id)
    assert action["context"] == {"default_deal_id": deal.id}
    euro = env["locale.currency"].search([("name", "=", "EUR")])
    deal.currency_id = euro
    names = ["deal_id", "contact_id", "currency_id"]
    orders = env["sales.order"].with_context(**action["context"])
    assert orders.default_get(names) == {
        "deal_id": deal.id, "contact_id": shelves.customer.id, "currency_id": euro.id,
    }  # fmt: skip
    # somebody who may not see the deal learns nothing of it
    user = colleague("sales.group_all")
    env.invalidate_all()
    with pytest.raises(AccessError):
        orders.with_user(user.id).default_get(names)


@pytest.mark.parametrize(
    ("groups", "seen"),
    [(["crm.group_all"], (0, False)), (["crm.group_all", "sales.group_all"], (2, True))],
)
def test_orders_are_counted_for_who_may_see_them(env, shelves, order, colleague, groups, seen):
    order(1)
    order(2)
    deal = shelves.deal.with_user(colleague(*groups).id)
    env.invalidate_all()
    assert (deal.order_count, deal.can_order) == seen


def test_counting_orders_takes_one_statement(env, shelves):
    shelves.deal.copy()
    deals = env["crm.deal"].search([])
    deals.mapped("name")
    with assert_query_count(env, 1):
        deals.mapped("order_count")


def test_off_and_on_again_loses_nothing(new_database, tmp_path):
    """The *Done when* of P28.5."""
    with new_database() as db:
        loader = Loader(db, data_dir=tmp_path)
        with loader.init(["crm_sales"]).environment() as env:
            customer = env["contact.contact"].create({"name": "Cedar"})
            shelf = env["catalog.product"].create({"name": "Shelf", "price": 300})
            deal = env["crm.deal"].create(
                {"name": "Shelves", "contact_id": customer.id, "amount": 1000}
            )
            order = env["sales.order"].create({
                "contact_id": customer.id, "deal_id": deal.id,
                "line_ids": [Command.create({"product_id": shelf.id, "quantity": 2})],
            })  # fmt: skip
            deal.pipeline_id.win_on_order = False
            assert deal.value == 600
            ids = deal.id, order.id

        with loader.switch_off(["crm_sales"]).environment() as env:
            deal, order = env["crm.deal"].browse(ids[0]), env["sales.order"].browse(ids[1])
            assert "deal_id" not in order._fields and "order_ids" not in deal._fields
            arch = str(env["crm.deal"].get_views([[None, "form"]])["views"]["form"]["arch"])
            assert "crm_sales" not in arch
            deal.amount = 1500
            order.line_ids.quantity = 3
            order.action_confirm()
            env.flush_all()
            assert (deal.value, deal.kind) == (1500, "open")

        with loader.install(["crm_sales"]).environment() as env:
            deal, order = env["crm.deal"].browse(ids[0]), env["sales.order"].browse(ids[1])
            assert (order.deal_id, deal.order_ids) == (deal, order)
            assert not deal.pipeline_id.win_on_order and deal.value_from_orders
            assert (deal.amount, deal.value, deal.kind) == (1500, 900, "open")
