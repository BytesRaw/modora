# SPDX-License-Identifier: Apache-2.0
"""Orders that belong to a deal, and win it."""

# pyright: reportAttributeAccessIssue=false
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from modora import api, fields, models, ui, view


class ShopOrderDeal(models.Model):
    _inherit = "shop.order"

    deal_id = fields.Many2one("crm.deal", string="Deal", ondelete="set null", index=True)

    def default_get(self, fields_list: Iterable[str]) -> dict[str, Any]:
        """An order made from a deal is for the deal's customer, in the deal's currency."""
        names = list(fields_list)
        values = super().default_get(names)
        deal_id = self.env.context.get("default_deal_id")
        if isinstance(deal_id, int) and not isinstance(deal_id, bool):
            deal = self.env["crm.deal"].search([("id", "=", deal_id)])  # none: not theirs to read
            for name, found in (("customer_id", deal.organization_id or deal.contact_id),
                                ("currency_id", deal.currency_id)):  # fmt: skip
                if name in names and found and f"default_{name}" not in self.env.context:
                    values[name] = found.id
        return values

    @api.onchange("deal_id")
    def _onchange_deal(self) -> None:
        """The customer of a deal's order is the deal's."""
        if self.deal_id and not self.customer_id:
            self.customer_id = self.deal_id.organization_id or self.deal_id.contact_id

    def action_confirm(self) -> bool:
        """The customer said yes: the open deals of the orders are won."""
        result = super().action_confirm()
        self.sudo().mapped("deal_id")._ordered(self.env.user)
        return result

    @view(id="order_form_deal", inherit_id="shop.order_form")
    def _view_form_deal(self) -> Any:
        return ui.inherit(ui.after(
            ui.field("customer_id"), ui.field("deal_id", readonly="state != 'draft'"),
        ))  # fmt: skip

    @view(id="order_search_deal", inherit_id="shop.order_search")
    def _view_search_deal(self) -> Any:
        return ui.inherit(ui.after(ui.field("customer_id"), ui.field("deal_id")))
