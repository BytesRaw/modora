# SPDX-License-Identifier: Apache-2.0
"""Customers' orders: an Orders button on the contact form, added by view inheritance."""

from __future__ import annotations

from typing import Any

from modora import api, fields, models, ui, view


class ShopContact(models.Model):
    _inherit = "contact.contact"

    order_ids = fields.One2many("shop.order", "customer_id", string="Orders")
    order_count = fields.Integer(compute="_compute_order_count", string="Orders")

    @api.depends("order_ids")
    def _compute_order_count(self) -> None:
        ids = [contact.id for contact in self if contact.id]
        counts: dict[int, int] = {}
        if ids:
            groups = self.env["shop.order"].read_group(
                [("customer_id", "in", ids)], ["customer_id"], ["__count"]
            )
            counts = {row["customer_id"]: row["__count"] for row in groups}
        for contact in self:
            contact.order_count = counts.get(contact.id, 0)

    @view(id="contact_form_orders", inherit_id="contact.contact_form")
    def _view_form_orders(self) -> Any:
        return ui.inherit(
            ui.inside(
                ui.stat_buttons(),
                ui.stat_button(
                    "shop.action_customer_orders",
                    type="action",
                    string="Orders",
                    icon="cart",
                    count="order_count",
                ),
            ),
        )
