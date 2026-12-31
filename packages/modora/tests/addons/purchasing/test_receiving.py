# SPDX-License-Identifier: Apache-2.0
"""P29.3: what came, what is missing and late, and what was spent."""

from __future__ import annotations

from datetime import timedelta

import pytest

from modora.exceptions import UserError
from modora.orm import Command, fields


@pytest.fixture
def order(own, shop):
    made = own["purchasing.order"].create({"contact_id": shop.north.id, "line_ids": [
        Command.create({"product_id": shop.paper.id, "quantity": 100, "price": 5, "days": 10}),
        Command.create({"product_id": shop.toner.id, "quantity": 2, "price": 70, "days": 3}),
    ]})  # fmt: skip
    made.action_order()
    return made


def receive(order, *quantities, **values):
    action = order.action_receive()
    wizard = order.env["purchasing.receive"].with_context(**action["context"]).create(values)
    for line, quantity in zip(wizard.line_ids, quantities, strict=True):
        line.quantity = quantity
    wizard.action_receive()


def test_a_partly_received_order_shows_what_is_missing(own, order):
    today = fields.Date.today(order)
    assert order.receipt_state == "nothing" and order.due_date == today + timedelta(3)
    receive(order, 60, 2, reference="N-17")
    assert order.receipt_state == "part"
    assert order.line_ids.mapped("quantity_missing") == [40, 0]
    assert order.due_date == today + timedelta(10)
    receipt = order.receipt_ids
    assert (receipt.reference, receipt.user_id) == ("N-17", own.user)
    assert receipt.line_ids.mapped("quantity") == [60, 2]
    # the next time, only what is missing is proposed
    wizard = own["purchasing.receive"].with_context(active_id=order.id).create({})
    assert wizard.line_ids.mapped("quantity") == [40]
    assert wizard.line_ids.missing == 40
    receive(order, 45)  # more than ordered is taken too
    assert order.receipt_state == "all" and not order.due_date
    with pytest.raises(UserError, match="received or billed already"):
        order.action_cancel()


def test_nothing_strange_is_received(own, order, shop):
    with pytest.raises(UserError, match="Say what came"):
        receive(order, 0, 0)
    with pytest.raises(UserError, match="Less than nothing"):
        receive(order, -1, 0)
    other = own["purchasing.order"].create({"contact_id": shop.south.id, "line_ids": [
        Command.create({"product_id": shop.paper.id})]})  # fmt: skip
    with pytest.raises(UserError, match="not ordered yet"):
        other.action_receive()
    wizard = own["purchasing.receive"].with_context(active_id=order.id).create({})
    wizard.line_ids[0].line_id = other.line_ids
    with pytest.raises(UserError, match="Say what came"):
        wizard.action_receive()


def test_late_deliveries(env, own, order):
    orders, lines = own["purchasing.order"], own["purchasing.order.line"]
    late = [("is_late", "=", True)]
    assert not orders.search(late) and not order.is_late
    order._put({"date_ordered": fields.Date.today(order) - timedelta(5)})
    assert order.is_late and orders.search(late) == order
    assert orders.search([("is_late", "=", False)]) == orders
    assert lines.search(late) == order.line_ids[1], "the paper has five more days"
    action = order.action_ask_late()
    wizard = own["purchasing.send"].with_context(**action["context"]).create({})
    assert "2 Piece Toner" in wizard.body and "Paper (" not in wizard.body
    order.action_receive_all()
    assert not order.is_late and not lines.search(late)
    assert order.line_ids.mapped("days_late") == [0, 2]
    with pytest.raises(UserError, match="Nothing is still to come"):
        order.action_ask_late()


def test_the_day_the_supplier_names_counts(order):
    order.expected_date = fields.Date.today(order) + timedelta(30)
    assert set(order.line_ids.mapped("expected_date")) == {order.expected_date}
    assert order.due_date == order.expected_date


def test_an_order_is_changed_as_a_new_version(order):
    with pytest.raises(UserError, match="Use “Change”"):
        order.line_ids[0].write({"price": 4})
    with pytest.raises(UserError, match="Cancel"):
        order.sudo().unlink()
    order.action_revise()
    assert (order.state, order.version) == ("draft", 2)
    log = order.env["mail.message"].sudo().search([("res_model", "=", order._name),
                                                   ("res_id", "=", order.id)])  # fmt: skip
    kept = log.mapped("attachment_ids")
    assert kept.mapped("name") == [f"{order.name}.pdf"]
    order.line_ids[0].write({"price": 4})
    order.action_order()
    assert order.total == 540 and "version 2" in order._title()


def test_spending(own, env, order, shop):
    own["purchasing.order"].create({"contact_id": shop.north.id, "line_ids": [
        Command.create({"product_id": shop.paper.id})]})  # fmt: skip
    groups = own["purchasing.order.line"].read_group(
        [("ordered", "=", True)], ["contact_id", "category_id"], ["spent:sum"]
    )  # fmt: skip
    assert [(g["contact_id"], g["spent:sum"]) for g in groups] or groups
    assert sum(line.spent for line in order.line_ids) == order.spent == 640
    assert order.line_ids.mapped("category_id") == shop.office


def test_receiving_many_orders_at_once(env, own, shop):
    def ran(count: int) -> int:
        orders = own["purchasing.order"].create([
            {"contact_id": shop.north.id, "line_ids": [
                Command.create({"product_id": shop.paper.id, "price": 5, "days": 2})]}
            for _i in range(count)
        ])  # fmt: skip
        env.flush_all()
        env.invalidate_all()
        before = env.cr.query_count
        orders.action_order()
        orders.action_receive_all()
        env.flush_all()
        assert set(orders.mapped("receipt_state")) == {"all"}
        return env.cr.query_count - before

    ran(2)
    assert ran(12) <= ran(3) + 2
