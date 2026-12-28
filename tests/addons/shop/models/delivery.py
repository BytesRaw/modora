# SPDX-License-Identifier: Apache-2.0
"""Planned deliveries of an order's lines: a line of 100 pieces may come in several parts. They
are edited in the form of the line, over the form of the order, and saved with it."""

from __future__ import annotations

from modora import fields, models


class ShopDelivery(models.Model):
    _name = "shop.delivery"
    _description = "Planned delivery"
    _order = "date, id"

    line_id = fields.Many2one("shop.order.line", string="Order line", required=True,
                              ondelete="cascade", index=True)  # fmt: skip
    date = fields.Date(required=True, default=fields.Date.today)
    quantity = fields.Float(default=1.0, digits=(16, 2))
    note = fields.Char(string="Instructions")

    _quantity_positive = models.Constraint("quantity > 0", "A delivery needs a quantity.")
