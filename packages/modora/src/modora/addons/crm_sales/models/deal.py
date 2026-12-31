# SPDX-License-Identifier: Apache-2.0
"""Deals with orders: what they are worth, and how they are won."""

# pyright: reportAttributeAccessIssue=false
from __future__ import annotations

from typing import Any

from modora import _, api, fields, models, ui, view

OPEN = ("draft", "sent")


class CrmPipelineOrders(models.Model):
    _inherit = "crm.pipeline"

    win_on_order = fields.Boolean(string="Orders win deals", default=True, help="Confirming an "
                                  "order of a deal moves the deal to the won stage.")  # fmt: skip

    @view(id="pipeline_form_orders", inherit_id="crm.pipeline_form")
    def _view_form_orders(self) -> Any:
        return ui.inherit(ui.after(ui.field("currency_id"), ui.field("win_on_order")))


class CrmDealOrders(models.Model):
    _inherit = "crm.deal"

    order_ids = fields.One2many("sales.order", "deal_id", string="Orders")
    value_from_orders = fields.Boolean(string="Worth its orders", default=True, help="The "
                                       "one-off value is that of the confirmed orders without "
                                       "taxes, or of the latest quotation until there is one.")  # fmt: skip
    order_count = fields.Integer(string="Orders", compute="_compute_order_count")
    can_order = fields.Boolean(compute="_compute_order_count")

    @api.depends("order_ids")
    def _compute_order_count(self) -> None:
        """Counted for those who may read orders (one query)."""
        orders = self.env["sales.order"]
        allowed = orders._access_info("read")[0]
        rows = orders.read_group(
            [("deal_id", "in", [d.id for d in self if type(d.id) is int])], ["deal_id"]
        ) if allowed else []  # fmt: skip
        counts = {row["deal_id"]: row["__count"] for row in rows}
        for deal in self:
            deal.order_count = counts.get(deal.id, 0)
            deal.can_order = allowed

    # everything the CRM's own method depends on, and the orders
    @api.depends("amount", "recurring_amount", "recurring_period", "currency_id",
                 "company_id.currency_id", "value_from_orders", "order_ids.state",
                 "order_ids.untaxed", "order_ids.currency_id")  # fmt: skip
    def _compute_value(self) -> None:
        super()._compute_value()

    @api.private
    def _amounts(self) -> list[tuple[float, Any]]:
        once, *others = super()._amounts()
        orders = self.sudo()._counted_orders() if self.value_from_orders else None
        if not orders:
            return [once, *others]
        return [*((order.untaxed, order.currency_id) for order in orders), *others]

    @api.private
    def _counted_orders(self) -> Any:
        """The confirmed orders, or the latest quotation while there is none."""
        sure = self.order_ids.filtered(lambda order: order.state == "confirmed")
        drafts = self.order_ids.filtered(lambda order: order.state in OPEN)
        return sure or drafts.sorted("id")[-1:]

    @api.private
    def _ordered(self, who: str) -> None:
        """An order of these deals (superuser) was confirmed by ``who``."""
        won = self.filtered(lambda d: d.kind == "open" and d.pipeline_id.win_on_order)
        if won:  # the customer has decided: what a stage asks for does not hold the order back
            won.with_context(crm_gate=False)._close("won")
            text = _("Won by an order that %s confirmed.", who)
            won._message_log_many(dict.fromkeys(won.ids, f"<p>{text}</p>"))

    @api.private
    def _recompute_value(self) -> None:
        """Work out again what these deals are worth."""
        self._mark_to_compute(self._fields["value"], set())
        self.env.flush_all()

    @view(id="deal_form_orders", inherit_id="crm.deal_form")
    def _view_form_orders(self) -> Any:
        return ui.inherit(
            ui.before(ui.button("action_won"), ui.button(
                "crm_sales.action_new_order", type="action", string="New quotation",
                invisible="kind != 'open' or not id or not can_order",
            )),
            ui.inside(ui.stat_buttons(), ui.stat_button(
                "crm_sales.action_deal_orders", type="action", string="Orders", icon="cart",
                count="order_count", invisible="not can_order",
            )),
            ui.after(ui.field("amount"),
                     ui.field("value_from_orders", invisible="not order_count")),
        )  # fmt: skip
