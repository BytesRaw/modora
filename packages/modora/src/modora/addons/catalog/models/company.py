# SPDX-License-Identifier: Apache-2.0
"""What the catalogue adds to companies, contacts and the Settings page."""

from __future__ import annotations

from typing import Any

from modora import ui, view
from modora.orm import fields, models


class Company(models.Model):
    _inherit = "org.company"

    sale_tax_id = fields.Many2one("catalog.tax", string="Tax of new products when sold",
                                  ondelete="set null")  # fmt: skip
    purchase_tax_id = fields.Many2one("catalog.tax", string="Tax of new products when bought",
                                      ondelete="set null")  # fmt: skip
    pricelist_id = fields.Many2one("catalog.pricelist", string="Default price list",
                                   ondelete="set null")  # fmt: skip


class Contact(models.Model):
    _inherit = "contact.contact"

    pricelist_id = fields.Many2one(
        "catalog.pricelist", string="Price list", per_company=True,
        groups="catalog.group_pricelists",
        help="Empty: that of the company the contact belongs to, else the default one.",
    )  # fmt: skip

    @view(id="contact_form_catalog", inherit_id="contact.contact_form")
    def _view_form(self) -> Any:
        return ui.inherit(ui.after(ui.field("ref"), ui.field("pricelist_id")))


class SysSettings(models.TransientModel):
    _inherit = "sys.settings"

    group_variants = fields.Boolean(
        "Variants", implies_group="catalog.group_variants",
        help="Products in several colours, sizes …",
    )  # fmt: skip
    group_packages = fields.Boolean(
        "Packages", implies_group="catalog.group_packages",
        help="Boxes and pallets with a barcode of their own.",
    )  # fmt: skip
    group_pricelists = fields.Boolean(
        "Price lists", implies_group="catalog.group_pricelists",
        help="Prices by customer, quantity, period and currency.",
    )  # fmt: skip
    sale_tax_id = fields.Many2one(related="company_id.sale_tax_id", readonly=False)
    purchase_tax_id = fields.Many2one(related="company_id.purchase_tax_id", readonly=False)
    pricelist_id = fields.Many2one(related="company_id.pricelist_id", readonly=False)

    @view(id="settings_form_catalog", inherit_id="base.settings_form")
    def _view_settings_form(self) -> Any:
        return ui.inherit(ui.inside(ui.sheet(), ui.group(
            ui.group(ui.field("group_variants"), ui.field("group_packages"),
                     ui.field("group_pricelists"), name="catalog_features"),
            ui.group(ui.field("sale_tax_id", domain="[('use', '!=', 'purchase')]"),
                     ui.field("purchase_tax_id", domain="[('use', '!=', 'sale')]"),
                     ui.field("pricelist_id", invisible="not group_pricelists"),
                     name="catalog_defaults"),
            string="Catalogue", name="catalog",
        )))  # fmt: skip
