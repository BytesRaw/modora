# SPDX-License-Identifier: Apache-2.0
"""Test models (a small contacts + shop world) and registry fixtures for the ORM tests."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest

from modora import api, fields, models
from modora.db import Database
from modora.exceptions import ValidationError
from modora.orm import Environment, Registry
from modora.orm.models import BaseModel


class Tag(models.Model):
    _name = "contact.tag"
    _description = "Tag"
    _order = "name"

    name = fields.Char(required=True)
    color = fields.Integer()
    contact_ids = fields.Many2many("contact.contact", string="Contacts")


class Country(models.Model):
    _name = "contact.country"
    _description = "Country"

    name = fields.Char(required=True)
    code = fields.Char(size=2)


class Contact(models.Model):
    _name = "contact.contact"
    _description = "Contact"
    _order = "name, id"

    name = fields.Char(required=True)
    email = fields.Char()
    active = fields.Boolean(default=True)
    is_company = fields.Boolean()
    country_id = fields.Many2one("contact.country")
    country_code = fields.Char(related="country_id.code")
    parent_id = fields.Many2one("contact.contact", ondelete="cascade")
    child_ids = fields.One2many("contact.contact", "parent_id")
    tag_ids = fields.Many2many("contact.tag", string="Tags")
    order_ids = fields.One2many("shop.order", "customer_id")
    order_count = fields.Integer(compute="_compute_order_count")
    data = fields.Json()

    @api.depends("order_ids")
    def _compute_order_count(self) -> None:
        for contact in self:
            contact.order_count = len(contact.order_ids)


class Order(models.Model):
    _name = "shop.order"
    _description = "Shop Order"
    _order = "date desc, id desc"

    name = fields.Char(required=True, default="New", index=True)
    date = fields.Datetime(default=fields.Datetime.now)
    customer_id = fields.Many2one("contact.contact", required=True, ondelete="restrict")
    customer_country_code = fields.Char(related="customer_id.country_id.code", string="Country")
    line_ids = fields.One2many("shop.order.line", "order_id")
    tag_ids = fields.Many2many("contact.tag")
    state = fields.Selection(
        [("draft", "Draft"), ("confirmed", "Confirmed"), ("cancelled", "Cancelled")],
        default="draft",
        required=True,
    )
    amount_total = fields.Float(compute="_compute_amount", store=True, digits=(16, 2))
    line_count = fields.Integer(compute="_compute_amount", store=True)
    note = fields.Text()
    priority = fields.Integer()
    deadline = fields.Date()

    @api.depends("line_ids.subtotal")
    def _compute_amount(self) -> None:
        for order in self:
            order.amount_total = sum(order.line_ids.mapped("subtotal"))
            order.line_count = len(order.line_ids)

    @api.constrains("state", "line_ids")
    def _check_lines(self) -> None:
        for order in self:
            if order.state == "confirmed" and not order.line_ids:
                raise ValidationError(f"Order {order.name} has no lines.")

    def action_confirm(self) -> bool:
        self.write({"state": "confirmed"})
        return True


class OrderLine(models.Model):
    _name = "shop.order.line"
    _description = "Shop Order Line"

    order_id = fields.Many2one("shop.order", required=True, ondelete="cascade", index=True)
    product = fields.Char(required=True)
    quantity = fields.Float(default=1.0)
    price = fields.Float()
    subtotal = fields.Float(compute="_compute_subtotal", store=True)
    order_state = fields.Selection(related="order_id.state")

    _quantity_positive = models.Constraint("quantity >= 0", "Quantity cannot be negative.")

    @api.depends("quantity", "price")
    def _compute_subtotal(self) -> None:
        for line in self:
            line.subtotal = line.quantity * line.price


SHOP_MODELS: list[type[BaseModel]] = [Tag, Country, Contact, Order, OrderLine]


@pytest.fixture(scope="module")
def shop_registry(new_database: Callable[[], Any]) -> Iterator[Registry]:
    """Registry with the shop models; its schema is created once per test module."""
    with new_database() as database:
        registry = Registry(database, SHOP_MODELS)
        registry.sync_schema()
        yield registry


@pytest.fixture
def env(shop_registry: Registry) -> Iterator[Environment]:
    """Superuser environment in a transaction that is rolled back after the test."""
    cr = shop_registry.cursor()
    try:
        yield Environment(cr, 1, {}, su=True)
    finally:
        cr.close()


@pytest.fixture
def make_registry(database: Database) -> Callable[..., Registry]:
    """Build (and sync) a registry from definitions on the test's own database."""

    def make(*definitions: type[BaseModel], sync: bool = True) -> Registry:
        registry = Registry(database, list(definitions))
        if sync:
            registry.sync_schema()
        return registry

    return make


@pytest.fixture
def data(env: Environment) -> dict[str, Any]:
    """A few contacts, tags and orders."""
    sa_ = env["contact.country"].create({"name": "Saudi Arabia", "code": "SA"})
    fr = env["contact.country"].create({"name": "France", "code": "FR"})
    vip, new = env["contact.tag"].create([{"name": "VIP"}, {"name": "New"}])
    alice = env["contact.contact"].create(
        {"name": "Alice", "country_id": sa_.id, "tag_ids": [vip.id]}
    )
    bob = env["contact.contact"].create(
        {"name": "Bob", "country_id": fr.id, "tag_ids": [vip.id, new.id]}
    )
    carol = env["contact.contact"].create({"name": "Carol", "active": False})
    orders = env["shop.order"].create(
        [
            {
                "name": f"SO{i}",
                "customer_id": (alice if i % 2 else bob).id,
                "date": f"2026-0{1 + i % 3}-1{i} 10:00:00",
                "line_ids": [
                    ("create", 0, {"product": "Pen", "quantity": i, "price": 2.5}),
                    ("create", 0, {"product": "Ink", "quantity": 1, "price": 10}),
                ],
            }
            for i in range(1, 6)
        ]
    )
    return {
        "sa": sa_,
        "fr": fr,
        "vip": vip,
        "new": new,
        "alice": alice,
        "bob": bob,
        "carol": carol,
        "orders": orders,
    }
