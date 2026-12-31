# SPDX-License-Identifier: Apache-2.0
"""What belongs to a product: the parts of a bundle, its packages and its suppliers."""

from __future__ import annotations

from typing import Any

from modora import _
from modora.exceptions import ValidationError
from modora.orm import api, fields, models


class CatalogBundleItem(models.Model):
    _name = "catalog.bundle.item"
    _description = "Part of a bundle"
    _order = "bundle_id, sequence, id"

    bundle_id = fields.Many2one("catalog.product", string="Bundle", required=True,
                                ondelete="cascade", index=True)  # fmt: skip
    sequence = fields.Integer(default=10)
    product_id = fields.Many2one("catalog.product", string="Product", required=True,
                                 ondelete="restrict", index=True)  # fmt: skip
    quantity = fields.Float(default=1.0, digits=(16, 6))
    unit_id = fields.Many2one(related="product_id.unit_id")

    _quantity_positive = models.Constraint("quantity > 0", "A bundle holds some of each part.")

    @api.constrains("bundle_id", "product_id")
    def _check_product(self) -> None:
        for item in self:
            if item.product_id.kind == "bundle":
                raise ValidationError(
                    _("A bundle does not hold another: %s.", item.product_id.name)
                )
            if item.product_id.has_options:
                raise ValidationError(_("Choose a variant of %s.", item.product_id.name))


class CatalogPackage(models.Model):
    _name = "catalog.package"
    _description = "Package"
    _custom_fields = True
    _order = "product_id, quantity, id"

    name = fields.Char(required=True, help="Box, pallet …")
    product_id = fields.Many2one("catalog.product", string="Product", required=True,
                                 ondelete="cascade", index=True)  # fmt: skip
    quantity = fields.Float(default=1.0, digits=(16, 6), help="In the unit of the product.")
    barcode = fields.Char()

    _barcode_unique = models.UniqueIndex("barcode", message="Another package has this barcode.")
    _quantity_positive = models.Constraint("quantity > 0", "A package holds something.")

    def create(self, vals_list: Any) -> Any:
        return super().create([_clean(vals) for vals in vals_list])

    def write(self, vals: dict[str, Any]) -> bool:
        return super().write(_clean(vals))

    @api.constrains("barcode")
    def _check_barcode(self) -> None:
        codes = [package.barcode for package in self if package.barcode]
        products = self.env["catalog.product"].sudo().with_context(active_test=False)
        used = products.search([("barcode", "in", codes)], limit=1) if codes else products
        if used:
            raise ValidationError(
                _("The barcode {code} is that of {product}.",
                  code=used.barcode, product=used.name)
            )  # fmt: skip


class CatalogSupplier(models.Model):
    _name = "catalog.supplier"
    _description = "Supplier of a product"
    _custom_fields = True
    _order = "product_id, sequence, min_quantity, id"

    product_id = fields.Many2one("catalog.product", string="Product", required=True,
                                 ondelete="cascade", index=True)  # fmt: skip
    sequence = fields.Integer(default=10)
    contact_id = fields.Many2one("contact.contact", string="Supplier", required=True,
                                 ondelete="cascade", index=True)  # fmt: skip
    code = fields.Char(string="Their reference", index=True)
    name = fields.Char(string="Their name", help="As it is on their price list.")
    currency_id = fields.Many2one("locale.currency", string="Currency", required=True,
                                  default=lambda self: self.env.company.currency_id.id or False,
                                  ondelete="restrict")  # fmt: skip
    price = fields.Monetary(help="For one unit of the product.")
    min_quantity = fields.Float(string="From quantity", digits=(16, 6))
    days = fields.Integer(string="Days to deliver")

    _price_positive = models.Constraint("price >= 0", "A price is not less than zero.")

    @api.depends("contact_id.name", "code")
    def _compute_display_name(self) -> None:
        for supplier in self:
            name = supplier.contact_id.name or ""
            supplier.display_name = f"{name} ({supplier.code})" if supplier.code else name


def _clean(vals: dict[str, Any]) -> dict[str, Any]:
    if "barcode" not in vals:
        return vals
    return {**vals, "barcode": "".join(str(vals["barcode"] or "").split()) or False}
