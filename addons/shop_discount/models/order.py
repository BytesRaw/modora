# SPDX-License-Identifier: Apache-2.0
"""Discounts on shop orders (ARCHITECTURE §4.3: extend a model in place, from another module)."""

# pyright: reportAttributeAccessIssue=false
from __future__ import annotations

from modora import _, api, fields, models
from modora.exceptions import UserError


class ShopOrderDiscount(models.Model):
    _inherit = "shop.order"

    discount = fields.Float(string="Discount (%)", digits=(5, 2), copy=True)
    amount_subtotal = fields.Monetary(string="Subtotal", compute="_compute_amount_total",
                                      store=True, currency_field="currency_id")  # fmt: skip
    amount_discount = fields.Monetary(string="Discount", compute="_compute_amount_total",
                                      store=True, currency_field="currency_id")  # fmt: skip

    _discount_range = models.Constraint(
        "discount >= 0 AND discount <= 100", "The discount is a percentage between 0 and 100."
    )

    @api.depends("line_ids.subtotal", "discount")
    def _compute_amount_total(self) -> None:
        super()._compute_amount_total()  # the shop's total of the lines
        for order in self:
            subtotal = order.amount_total
            order.amount_subtotal = subtotal
            order.amount_discount = round(subtotal * (order.discount or 0.0) / 100, 2)
            order.amount_total = subtotal - order.amount_discount

    def action_confirm(self) -> bool:
        self._check_discount_policy()
        return super().action_confirm()  # through every installed extension, then the shop's

    @api.private
    def _check_discount_policy(self) -> None:
        """Discounts above ``shop_discount.manager_limit`` percent need a shop manager."""
        limit = float(self.env["sys.config"].sudo().get_param("shop_discount.manager_limit") or 20)
        large = self.filtered(lambda order: order.discount > limit)
        if large and not self.env.su and not self._user_in_groups("shop.group_shop_manager"):
            raise UserError(
                _("A discount above %s%% must be confirmed by a shop manager (%s).",
                  limit, ", ".join(large.mapped("name")))
            )  # fmt: skip

    @api.private
    def _report_totals(self) -> list[str]:
        totals = super()._report_totals()
        return ["amount_subtotal", "discount", "amount_discount", *totals]
