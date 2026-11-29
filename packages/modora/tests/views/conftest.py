# SPDX-License-Identifier: Apache-2.0
"""Models for the view tests (contacts and orders, defined as if in a ``shop`` addon)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest

from modora import api, fields, models
from modora.db import Database
from modora.orm import Environment, Registry
from modora.orm.models import BaseModel


class Tag(models.Model):
    _name = "contact.tag"
    _module = "shop"

    name = fields.Char(required=True)


class Contact(models.Model):
    _name = "contact.contact"
    _module = "shop"

    name = fields.Char(required=True)
    email = fields.Char()
    note = fields.Text()
    parent_id = fields.Many2one("contact.contact")
    child_ids = fields.One2many("contact.contact", "parent_id")
    tag_ids = fields.Many2many("contact.tag")
    order_count = fields.Integer(compute="_compute_order_count")

    def _compute_order_count(self) -> None:
        for contact in self:
            contact.order_count = 0


class Order(models.Model):
    _name = "shop.order"
    _module = "shop"

    name = fields.Char(required=True, default="New")
    date = fields.Date()
    customer_id = fields.Many2one("contact.contact", required=True)
    state = fields.Selection([("draft", "Draft"), ("done", "Done")], default="draft")
    amount_total = fields.Float()
    line_ids = fields.One2many("shop.order.line", "order_id")
    note = fields.Text()

    def action_confirm(self) -> bool:
        self.state = "done"
        return True

    def _internal(self) -> None:
        pass

    @api.private
    def recompute_all(self) -> None:
        pass


class OrderLine(models.Model):
    _name = "shop.order.line"
    _module = "shop"

    order_id = fields.Many2one("shop.order", required=True, ondelete="cascade")
    product = fields.Char()
    quantity = fields.Float(default=1)
    price = fields.Float()


SHOP = [Tag, Contact, Order, OrderLine]


@pytest.fixture
def build(database: Database) -> Callable[..., Registry]:
    """``build(*definitions)``: a registry of the shop models plus ``definitions``."""

    def make(*definitions: type[BaseModel]) -> Registry:
        return Registry(database, [*SHOP, *definitions])

    return make


@pytest.fixture
def registry(build: Callable[..., Registry]) -> Registry:
    return build()


@pytest.fixture
def env_of() -> Iterator[Callable[[Registry], Environment]]:
    """``env_of(registry)``: a superuser environment (no queries are expected)."""
    cursors: list[Any] = []

    def make(registry: Registry) -> Environment:
        cr = registry.cursor()
        cursors.append(cr)
        return Environment(cr, 1, {}, su=True)

    yield make
    for cr in cursors:
        cr.close()
