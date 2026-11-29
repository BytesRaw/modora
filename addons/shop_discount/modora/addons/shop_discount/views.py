# SPDX-License-Identifier: Apache-2.0
"""The discount in the shop's views (ARCHITECTURE §6.3: inherit views from another module)."""

from __future__ import annotations

from typing import Any

from modora import models, ui, view


class ShopOrderDiscountViews(models.Model):
    _inherit = "shop.order"

    @view(id="order_form_discount", inherit_id="shop.order_form")
    def _view_form_discount(self) -> Any:
        return ui.inherit(
            ui.after(ui.field("currency_id"),
                     ui.field("discount", readonly="state != 'draft'")),
            ui.before(ui.field("amount_total"),
                      ui.field("amount_subtotal", invisible="not discount"),
                      ui.field("amount_discount", invisible="not discount")),
        )  # fmt: skip

    @view(id="order_list_discount", inherit_id="shop.order_list")
    def _view_list_discount(self) -> Any:
        return ui.inherit(
            ui.before(ui.field("amount_total"), ui.field("discount", optional="show")),
        )

    @view(id="order_search_discount", inherit_id="shop.order_search")
    def _view_search_discount(self) -> Any:
        return ui.inherit(
            ui.xpath("//filter[@name='done']", position="after")(
                ui.filter("discounted", "Discounted", domain=[("discount", ">", 0)])
            ),
        )
