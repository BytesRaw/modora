# SPDX-License-Identifier: Apache-2.0
"""Quotations and orders: lines, versions, templates, progress and rights."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from modora.exceptions import AccessError, UserError
from modora.orm import Command, fields


def test_a_quotation_becomes_an_order(env, quote, shop):
    order = quote()
    assert order.name.startswith("S0") and order.state == "draft"
    assert (order.untaxed, order.tax_amount, order.total) == (880, 132, 1012)
    assert order.line_ids[0].description == "Height 70 to 120 cm."
    assert order.valid_until == fields.Date.today(order) + timedelta(days=30)
    order.action_confirm()
    assert order.state == "confirmed"
    assert order.date_confirmed == fields.Date.today(order)
    assert shop.alice in env["mail.follower"].search(
        [("res_model", "=", "sales.order"), ("res_id", "=", order.id)]
    ).mapped("contact_id")
    line = order.line_ids[0]
    assert line.sold and line.revenue == 800 and line.date == order.date_confirmed


def test_an_order_needs_products(env, quote):
    order = quote({"kind": "section", "description": "Hardware"})
    with pytest.raises(UserError, match="has no products"):
        order.action_confirm()


def test_sections_notes_and_options(env, quote, shop):
    order = quote(
        {"kind": "section", "description": "Hardware", "product_id": shop.desk.id, "price": 9},
        (shop.desk, 1), (shop.lamp, 1),
        {"kind": "note", "description": "Delivered in March"},
        {"kind": "section", "description": "Work"},
        (shop.setup, 2),
        {"product_id": shop.lamp.id, "quantity": 10, "optional": True},
    )  # fmt: skip
    section, desk, _lamp, note, work, _setup, option = order.line_ids
    assert not section.product_id and section.price == 0 and note.total == 0
    assert order.untaxed == 600
    assert (option.untaxed, option.total, option.counts) == (400, 460, False)
    assert order._section_total(section) == 440 and order._section_total(work) == 160
    option.chosen = True
    assert order.untaxed == 1000 and order._section_total(work) == 560
    assert order.margin == 1000 - 250 - 15 - 150
    order.action_confirm()
    assert order.line_ids.filtered("sold") == desk | _lamp | _setup | option


def test_what_is_sent_does_not_change(env, quote, shop):
    order = quote()
    line = order.line_ids[0]
    order.action_mark_sent()
    for change in (
        lambda: order.write({"contact_id": shop.bob.id}),
        lambda: order.write({"line_ids": [Command.create({"product_id": shop.lamp.id})]}),
        lambda: line.write({"price": 1}),
        lambda: line.unlink(),
        lambda: env["sales.order.line"].create([{"order_id": order.id, "quantity": 1}]),
    ):
        with pytest.raises(UserError, match="not a draft any more"), env.cr.savepoint():
            change()
        env.invalidate_all()
    with pytest.raises(UserError, match="follow from its buttons"):
        order.write({"state": "confirmed"})
    order.write({"customer_reference": "PO-7", "state": "sent"})  # as a form sends it
    # a context a client sends opens nothing
    seller = env(su=False)["sales.order"].browse(order.id).with_context(document_open=True)
    with pytest.raises(UserError, match="not a draft any more"):
        seller.write({"contact_id": shop.bob.id})


def test_versions_are_kept_and_put_back(env, quote, shop):
    order = quote((shop.desk, 2), {"kind": "note", "description": "Fragile"}, intro="Dear Alice")
    order.action_confirm()
    order.action_revise()
    assert (order.state, order.version, order.date_confirmed) == ("draft", 2, None)
    kept = order.version_ids
    assert (kept.version, kept.total) == (1, 920) and kept.document.startswith(b"%PDF")
    order.write({"intro": "Again", "line_ids": [Command.clear()]})
    order.line_ids = [Command.create({"product_id": shop.lamp.id, "price": 1})]
    order.action_mark_sent()
    kept.action_restore()
    assert (order.state, order.version, order.total, order.intro) == (
        "draft", 3, 920, "Dear Alice",
    )  # fmt: skip
    lines: Any = order.line_ids
    assert lines.mapped("kind") == ["product", "note"]
    env.flush_all()
    env.invalidate_all()
    assert order.version_ids.mapped("version") == [2, 1]
    with pytest.raises(UserError, match="stays as it was"):
        kept.write({"total": 1})


def test_delivered_and_invoiced(env, quote):
    order = quote()
    with pytest.raises(UserError, match="Only confirmed"):
        order.action_deliver()
    order.action_confirm()
    assert (order.delivery_state, order.invoice_state) == ("nothing", "nothing")
    order.sold_ids[0].quantity_delivered = 1
    assert order.delivery_state == "part"
    order.action_deliver()
    assert (order.delivery_state, order.invoice_state) == ("all", "nothing")
    with pytest.raises(UserError, match="delivered or invoiced already"):
        order.action_cancel()
    order.line_ids.write({"quantity_delivered": 0})
    order.action_cancel()
    order.unlink()


def test_expired(env, quote):
    today = fields.Date.today(env["sales.order"])
    old = quote(valid_until=today - timedelta(days=1))
    new, ever = quote(valid_until=today), quote(valid_until=False)
    orders = env["sales.order"]
    assert old.is_expired and not new.is_expired and not ever.is_expired
    assert orders.search([("is_expired", "=", True)]) == old
    assert set(orders.search([("is_expired", "=", False)])) == {new, ever}
    old.action_confirm()  # a colleague may
    assert not old.is_expired


def test_templates(env, quote, shop):
    template = env["sales.template"].create({
        "name": "Workplace", "valid_days": 10, "terms": "Paid in 30 days", "line_ids": [
            Command.create({"kind": "section", "description": "Desk", "sequence": 1}),
            Command.create({"product_id": shop.desk.id, "sequence": 2}),
            Command.create({"product_id": shop.lamp.id, "optional": True, "sequence": 3}),
        ],
    })  # fmt: skip
    orders = env["sales.order"]
    order = orders.create({"contact_id": shop.alice.id, "template_id": template.id})
    assert order.line_ids.mapped("kind") == ["section", "product", "product"]
    assert (order.untaxed, order.terms) == (400, "Paid in 30 days")
    assert order.valid_until == fields.Date.today(order) + timedelta(days=10)
    order.action_use_template()
    assert len(order.line_ids) == 6 and order.untaxed == 800
    own = quote(template_id=template.id)
    assert len(own.line_ids) == 2, "lines of its own stay alone"
    action = order.action_save_template()
    assert len(env["sales.template"].browse(action["res_id"]).line_ids) == 6


def test_copy_starts_over(env, quote):
    order = quote(customer_reference="PO-7")
    order.action_confirm()
    order.action_deliver()
    copy = order.copy()
    assert (copy.state, copy.version, copy.customer_reference) == ("draft", 1, None)
    assert copy.name != order.name and copy.total == order.total
    assert copy.delivery_state == "nothing" and not copy.date_confirmed


def test_orders_from_elsewhere(env, shop):
    day = fields.Date.today(env["sales.order"]) - timedelta(days=400)
    order = env["sales.order"].create({
        "name": "OLD-1", "contact_id": shop.alice.id, "date": day, "state": "confirmed",
        "line_ids": [Command.create({"product_id": shop.desk.id, "price": 300})],
    })  # fmt: skip
    assert (order.name, order.state, order.date_confirmed) == ("OLD-1", "confirmed", day)
    assert order.line_ids.sold


def test_other_currencies_and_costs(env, quote, shop):
    euro = env.ref("locale.currency_EUR")
    own = env.company.currency_id
    env["locale.currency.rate"].create({
        "currency_id": euro.id, "rate": 0.5, "date": "2020-01-01", "company_id": env.company.id,
    })  # fmt: skip
    order = quote((shop.desk, 1), currency_id=euro.id)
    line = order.line_ids
    assert own != euro and line.cost == 125 and line.price == 200
    assert (line.untaxed, line.revenue) == (200, 400)
    assert (line.margin, line.company_margin) == (75, 150)
    shop.desk.cost = 300
    assert line.cost == 125, "a cost stays what it was"


def test_who_sees_what(env, quote, people):
    mine, other = quote(user_id=people.anna.id), quote(user_id=people.carla.id, team_id=False)
    for user in (people.anna, people.ben, people.carla):
        user.write({"company_id": env.company.id})
    seen = {
        user.login: set(env(user=user.id, su=False)["sales.order"].search([]).ids)
        for user in (people.anna, people.ben, people.carla, people.dora)
    }
    both = {mine.id, other.id}
    assert mine.team_id != people.team or seen["ben"] == {mine.id}
    assert seen["anna"] == {mine.id} and seen["carla"] == seen["dora"] == both
    # what they write is theirs at once, with its lines
    given = {"contact_id": other.contact_id.id, "line_ids": [Command.create({"description": "A"})]}
    written = env(user=people.anna.id, su=False)["sales.order"].create(given)
    assert written.line_ids.mapped("description") == ["A"]
    written.sudo().unlink()
    lines = env(user=people.anna.id, su=False)["sales.order.line"].search([])
    assert set(lines.mapped("order_id").ids) == {mine.id}
    with pytest.raises(AccessError):
        lines.read(["margin"])
    with pytest.raises(AccessError):
        env(user=people.anna.id, su=False)["sales.order"].browse(other.id).action_confirm()


def test_confirming_many_orders_takes_as_many_statements_as_few(env, quote):
    def ran(orders) -> int:
        env.flush_all()
        env.invalidate_all()
        before = env.cr.query_count
        orders.action_confirm()
        env.flush_all()
        return env.cr.query_count - before

    many = env["sales.order"].browse([quote().id for _i in range(12)])
    assert ran(many[:10]) <= ran(many[10:]) < 45


def test_a_discount_without_a_price_stays(env, quote, shop):
    order = quote()
    line = env["sales.order.line"].create({
        "order_id": order.id, "product_id": shop.lamp.id, "discount": 10,
        "tax_ids": [Command.set([])],
    })  # fmt: skip
    assert (line.price, line.discount, line.price_manual) == (shop.lamp.price, 10, False)


def test_a_button_in_the_wrong_status_says_so(quote):
    order = quote()
    order.action_confirm()
    with pytest.raises(UserError, match="this cannot be done now, its status is “Order”"):
        order.action_mark_sent()


def test_links_to_orders_of_other_companies_stay_theirs(env, quote, people, shop):
    """Who sees all orders sees those of their companies, and so their links."""
    other = env["org.company"].create({"name": "Elsewhere"})
    here, there = quote(), quote(company_id=other.id)
    for order in (here, there):
        order._link_issue(shop.alice)
    links = env(user=people.carla.id, su=False)["mail.link"]
    assert links.search([]).mapped("res_id") == [here.id]
    there.company_id = here.company_id
    assert set(links.search([]).mapped("res_id")) == {here.id, there.id}
