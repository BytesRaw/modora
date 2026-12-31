# SPDX-License-Identifier: Apache-2.0
"""*Price check*: what a customer pays for some products and why, without making a document."""

from __future__ import annotations

from typing import Any

from modora import _, ui, view
from modora.orm import api, fields, models


class CatalogPriceCheck(models.TransientModel):
    _name = "catalog.price_check"
    _inherit = "catalog.document.mixin"
    _description = "Price check"

    contact_id = fields.Many2one(required=False, ondelete="cascade")
    pricelist_id = fields.Many2one(ondelete="cascade")
    line_ids = fields.One2many("catalog.price_check.line", "check_id", string="Products")

    def default_get(self, fields_list: Any) -> dict[str, Any]:
        """The default price list, for somebody without one of their own."""
        values = super().default_get(fields_list)
        if "pricelist_id" in fields_list and not values.get("pricelist_id"):
            pricelist = self.env["catalog.pricelist"]._of(self.env["contact.contact"])
            if pricelist:
                values.update(pricelist_id=pricelist.id, currency_id=pricelist.currency_id.id)
        return values

    def _compute_display_name(self) -> None:
        for check in self:
            check.display_name = _("Price check")

    @view(id="price_check_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(
            ui.group(
                ui.group(ui.field("contact_id", placeholder="Anybody"), ui.field("date"),
                         name="who"),
                ui.group(ui.field("pricelist_id", placeholder="None"), ui.field("currency_id"),
                         ui.field("company_id", invisible=True), name="how"),
            ),
            ui.field("line_ids", ui.list(
                ui.field("product_id", domain="[('can_sell', '=', True)]"),
                ui.field("option_ids", widget="many2many_tags",
                         domain="[('id', 'in', allowed_option_ids)]"),
                ui.field("allowed_option_ids", column_invisible=True),
                ui.field("quantity"), ui.field("unit_id"), ui.field("price"),
                ui.field("price_manual", column_invisible=True),
                ui.field("discount"), ui.field("total"),
                ui.field("tax_ids", widget="many2many_tags"), ui.field("price_note"),
                editable="bottom",
            ), nolabel=True),
            ui.group(
                ui.group(ui.field("tax_summary", invisible="not tax_summary"), name="taxes"),
                ui.group(ui.field("untaxed"), ui.field("tax_amount"), ui.field("total"),
                         name="totals"),
            ),
        ), string="Price check", delete=False)  # fmt: skip


class CatalogPriceCheckLine(models.TransientModel):
    _name = "catalog.price_check.line"
    _inherit = "catalog.line.mixin"
    _description = "Line of a price check"
    _document_field = "check_id"

    check_id = fields.Many2one("catalog.price_check", required=True, ondelete="cascade",
                               index=True)  # fmt: skip
    product_id = fields.Many2one(ondelete="cascade")
    allowed_option_ids = fields.Many2many("catalog.attribute.value",
                                          compute="_compute_allowed_option_ids")  # fmt: skip

    @api.depends("product_id")
    def _compute_allowed_option_ids(self) -> None:
        for line in self:
            line.allowed_option_ids = line.product_id.sudo().mapped("attribute_ids.value_ids")
