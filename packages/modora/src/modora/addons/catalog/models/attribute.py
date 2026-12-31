# SPDX-License-Identifier: Apache-2.0
"""What the variants of a product differ in: colour, size. A product says which values it comes
in and what some of them cost more; no variant is made for that (see ``product.py``)."""

from __future__ import annotations

from typing import Any

from modora import _, ui, view
from modora.exceptions import UserError, ValidationError
from modora.orm import api, fields, models


class CatalogAttribute(models.Model):
    _name = "catalog.attribute"
    _description = "Attribute"
    _custom_fields = True
    _order = "sequence, name, id"

    name = fields.Char(required=True, help="Colour, size, material …")
    sequence = fields.Integer(default=10)
    value_ids = fields.One2many("catalog.attribute.value", "attribute_id", string="Values",
                                copy=True)  # fmt: skip

    _name_unique = models.UniqueIndex("name", message="There is one attribute of each name.")

    def write(self, vals: dict[str, Any]) -> bool:
        result = super().write(vals)
        if "name" in vals:
            self.mapped("value_ids")._renamed()
        return result

    @view(id="attribute_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("sequence", widget="handle"), ui.field("name"),
                       ui.field("value_ids", widget="many2many_tags"), ui.custom_fields())  # fmt: skip

    @view(id="attribute_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(
            ui.group(ui.field("name"), ui.custom_fields(), name="main"),
            ui.field("value_ids", ui.list(ui.field("sequence", widget="handle"), ui.field("name"),
                                          ui.custom_fields(), editable="bottom")),
        ))  # fmt: skip


class CatalogAttributeValue(models.Model):
    _name = "catalog.attribute.value"
    _description = "Attribute value"
    _custom_fields = True
    _order = "attribute_id, sequence, id"

    name = fields.Char(required=True)
    attribute_id = fields.Many2one("catalog.attribute", string="Attribute", required=True,
                                   ondelete="cascade", index=True)  # fmt: skip
    sequence = fields.Integer(default=10)

    _name_unique = models.UniqueIndex(
        "attribute_id", "name", message="An attribute has each value once."
    )

    @api.depends("name", "attribute_id.name")
    def _compute_display_name(self) -> None:
        for value in self:
            value.display_name = f"{value.attribute_id.name}: {value.name}"

    @api.constrains("name")
    def _check_name(self) -> None:
        # the characters that part the options of a variant in a file
        for value in self:
            if any(c in value.name for c in ",،:"):
                raise ValidationError(_("A value has no comma or colon: %s", value.name))

    def write(self, vals: dict[str, Any]) -> bool:
        if "attribute_id" in vals and any(v.attribute_id.id != vals["attribute_id"] for v in self):
            raise UserError(_("A value stays with its attribute."))
        result = super().write(vals)
        if "name" in vals:
            self._renamed()
        return result

    def unlink(self) -> bool:
        self.check_access("unlink")
        used = self.env["catalog.product"].sudo().with_context(active_test=False).search(
            [("value_ids", "in", self.ids)], limit=1
        )  # fmt: skip
        if used:
            raise UserError(_("%s uses this value.", used.display_name))
        return super().unlink()

    @api.private
    def _renamed(self) -> None:
        """The variants with these values are called after them."""
        products = self.env["catalog.product"].sudo().with_context(active_test=False)
        products.search([("value_ids", "in", self.ids)])._name_variants()

    @view(id="value_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(ui.field("name"), ui.field("attribute_id"), ui.group_by("attribute_id"),
                         ui.custom_fields())  # fmt: skip


class CatalogProductAttribute(models.Model):
    _name = "catalog.product.attribute"
    _description = "Options of a product"
    _order = "product_id, sequence, id"

    product_id = fields.Many2one("catalog.product", string="Product", required=True,
                                 ondelete="cascade", index=True)  # fmt: skip
    sequence = fields.Integer(default=10)
    attribute_id = fields.Many2one("catalog.attribute", string="Attribute", required=True,
                                   ondelete="restrict", index=True)  # fmt: skip
    value_ids = fields.Many2many("catalog.attribute.value", string="Values")

    _once = models.UniqueIndex(
        "product_id", "attribute_id", message="A product has each attribute once."
    )

    @api.constrains("attribute_id", "value_ids")
    def _check_values(self) -> None:
        for line in self:
            if not line.value_ids:
                raise ValidationError(_("Choose the values of %s.", line.attribute_id.name))
            if line.value_ids.mapped("attribute_id") != line.attribute_id:
                raise ValidationError(
                    _("The values of %s belong to another attribute.", line.attribute_id.name)
                )
            if line.product_id.parent_id:
                raise ValidationError(_("A variant has no options of its own."))


class CatalogProductExtra(models.Model):
    _name = "catalog.product.extra"
    _description = "Extra price of an option"
    _order = "product_id, value_id"

    product_id = fields.Many2one("catalog.product", string="Product", required=True,
                                 ondelete="cascade", index=True)  # fmt: skip
    value_id = fields.Many2one("catalog.attribute.value", string="Option", required=True,
                               ondelete="cascade", index=True)  # fmt: skip
    currency_id = fields.Many2one(related="product_id.currency_id")
    amount = fields.Monetary(string="Extra price", help="Added to the price of the product.")

    _once = models.UniqueIndex(
        "product_id", "value_id", message="An option has one extra price for a product."
    )

    def create(self, vals_list: Any) -> Any:
        extras = super().create(vals_list)
        extras.mapped("product_id")._price_variants()
        return extras

    def write(self, vals: dict[str, Any]) -> bool:
        products = self.mapped("product_id")
        result = super().write(vals)
        (products | self.mapped("product_id"))._price_variants()
        return result

    def unlink(self) -> bool:
        products = self.mapped("product_id")
        result = super().unlink()
        products._price_variants()
        return result
