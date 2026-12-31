# SPDX-License-Identifier: Apache-2.0
"""Quotations to start from."""

from __future__ import annotations

from typing import Any

from modora import ui, view
from modora.addons.catalog.models.document import KINDS
from modora.orm import api, fields, models


class SalesTemplate(models.Model):
    _name = "sales.template"
    _description = "Quotation template"
    _order = "sequence, name, id"
    _custom_fields = True

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=10)
    company_id = fields.Many2one("org.company", string="Company", ondelete="cascade",
                                 help="Empty: for all companies.")  # fmt: skip
    valid_days = fields.Integer(string="Valid for (days)", help="0: as in the settings.")
    intro = fields.Text(string="Introduction")
    terms = fields.Text(help="Empty: those of the company.")
    line_ids = fields.One2many("sales.template.line", "template_id", string="Lines", copy=True)

    _valid_positive = models.Constraint("valid_days >= 0", "Days of validity are 0 or more.")

    @api.private
    def _lines(self) -> list[dict[str, Any]]:
        """The values of the lines an order gets: prices and taxes are the order's own."""
        return [
            {"sequence": line.sequence, "kind": line.kind, "product_id": line.product_id.id,
             "description": line.description or line.product_id.description or False,
             "quantity": line.quantity, "optional": line.optional,
             **({"unit_id": line.unit_id.id} if line.unit_id else {})}
            for line in self.line_ids
        ]  # fmt: skip

    @view(id="template_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("sequence", widget="handle"), ui.field("name"),
                       ui.field("valid_days"), ui.field("company_id", optional="hide"),
                       ui.custom_fields())  # fmt: skip

    @view(id="template_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(
            ui.group(
                ui.group(ui.field("name"), ui.field("valid_days"), ui.custom_fields(), name="main"),
                ui.group(ui.field("company_id"), ui.field("active"), name="where"),
            ),
            ui.notebook(
                ui.page("Lines", ui.field("line_ids", ui.list(
                    ui.field("sequence", widget="handle"),
                    ui.field("kind", column_invisible=True),
                    ui.field("product_id", domain="[('can_sell', '=', True)]"),
                    ui.field("description"), ui.field("quantity"), ui.field("unit_id"),
                    ui.field("optional"),
                    editable="bottom",
                    text_rows={"by": "kind", "text": "description", "headings": ["section"],
                               "notes": ["note"]},
                ), nolabel=True), name="lines"),
                ui.page("Texts", ui.group(ui.field("intro"), ui.field("terms"), name="texts"),
                        name="texts"),
            ),
        ))  # fmt: skip

    @view(id="template_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name"), ui.custom_fields(),
            ui.filter("archived", "Archived", domain=[("active", "=", False)]),
        )  # fmt: skip


class SalesTemplateLine(models.Model):
    _name = "sales.template.line"
    _description = "Line of a quotation template"
    _order = "sequence, id"

    template_id = fields.Many2one("sales.template", string="Template", required=True,
                                  ondelete="cascade", index=True)  # fmt: skip
    sequence = fields.Integer(default=10)
    kind = fields.Selection(KINDS, string="Kind of line", default="product", required=True)
    product_id = fields.Many2one("catalog.product", string="Product", ondelete="cascade")
    description = fields.Text()
    quantity = fields.Float(default=1.0, digits=(16, 6))
    unit_id = fields.Many2one("catalog.unit", string="Unit", ondelete="restrict")
    optional = fields.Boolean()

    @api.onchange("product_id")
    def _onchange_product(self) -> None:
        self.unit_id = self.product_id.unit_id
