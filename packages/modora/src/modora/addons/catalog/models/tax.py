# SPDX-License-Identifier: Apache-2.0
"""Taxes: percent or fixed, in the price or on top, and groups of them (ARCHITECTURE §5.9). What
they come to is computed by :mod:`modora.tools.amounts`, the same in SQL and in the client."""

from __future__ import annotations

from typing import Any

from modora import _, ui, view
from modora.exceptions import ValidationError
from modora.orm import api, fields, models
from modora.tools import amounts

KINDS = [("percent", "Percent of the price"), ("fixed", "Fixed, for each unit"),
         ("group", "Several taxes")]  # fmt: skip
USES = [("sale", "Sales"), ("purchase", "Purchases"), ("both", "Sales and purchases")]


class CatalogTax(models.Model):
    _name = "catalog.tax"
    _description = "Tax"
    _custom_fields = True
    _order = "sequence, id"

    name = fields.Char(required=True, help="e.g. VAT 15%")
    label = fields.Char(string="Printed as", help="On documents. Empty: the name.")
    kind = fields.Selection(KINDS, default="percent", required=True)
    use = fields.Selection(USES, string="For", default="both", required=True)
    rate = fields.Float(string="Rate (%)", digits=(9, 4))
    amount = fields.Monetary(string="Amount for each unit",
                             help="In the currency of the company.")  # fmt: skip
    currency_id = fields.Many2one("locale.currency", string="Currency", ondelete="restrict",
                                  default=lambda self: self.env.company.currency_id.id or False)  # fmt: skip
    included = fields.Boolean(string="In the price",
                              help="Prices of products with this tax already contain it.")  # fmt: skip
    in_base = fields.Boolean(string="Taxed by later taxes",
                             help="The taxes after it, in the order of the list, are also paid "
                                  "on this one: an excise under a VAT.")  # fmt: skip
    sequence = fields.Integer(default=10)
    child_ids = fields.Many2many("catalog.tax", string="Taxes", relation="catalog_tax_group_rel",
                                 column1="group_id", column2="tax_id")  # fmt: skip
    company_id = fields.Many2one("org.company", string="Company", ondelete="restrict",
                                 help="Empty: for all companies.")  # fmt: skip
    active = fields.Boolean(default=True)

    _rate_range = models.Constraint("rate >= -100 AND rate <= 1000", "A rate is -100 to 1000%.")

    @api.constrains("kind", "child_ids")
    def _check_group(self) -> None:
        for tax in self:
            if tax.kind == "group" and not tax.child_ids:
                raise ValidationError(_("Choose the taxes of %s.", tax.name))
            if tax.kind == "group" and any(child.kind == "group" for child in tax.child_ids):
                raise ValidationError(_("%s: a group holds no other group.", tax.name))

    @api.constrains("rate", "included", "in_base", "sequence")
    def _check_rate(self) -> None:
        for tax in self.filtered(lambda t: t.kind == "percent" and t.included):
            if tax.rate <= -100:
                raise ValidationError(_("%s would take the whole price.", tax.name))

    @api.private
    def _flat(self) -> Any:
        """These taxes, groups replaced by what they hold, each once and in order."""
        groups = self.filtered(lambda tax: tax.kind == "group")
        if not groups:
            return self
        return ((self - groups) | groups.sudo().mapped("child_ids").with_env(self.env)).filtered(
            "active"
        )

    @api.private
    def _exact(self, currency: Any = None, moment: Any = None) -> tuple[amounts.Tax, ...]:
        """These taxes for :func:`modora.tools.amounts.compute_taxes`, fixed amounts in
        ``currency``."""
        found = []
        for tax in self._flat().sudo():
            fixed = None
            if tax.kind == "fixed":
                fixed = tax.amount
                if currency and tax.currency_id and tax.currency_id != currency:
                    fixed = tax.currency_id.convert(fixed, currency, moment=moment)
            found.append(amounts.Tax(tax.id, rate=tax.rate, fixed=fixed, included=tax.included,
                                     in_base=tax.in_base, sequence=tax.sequence))  # fmt: skip
        return amounts.ordered(found)

    def unlink(self) -> bool:
        """Taxes that something was sold with are archived instead (by their Many2many links)."""
        self.check_access("unlink")
        products = self.env["catalog.product"].sudo().with_context(active_test=False)
        used = products.search(
            ["|", ("sale_tax_ids", "in", self.ids), ("purchase_tax_ids", "in", self.ids)], limit=1
        )  # fmt: skip
        if used:
            raise ValidationError(_("%s has this tax: archive the tax instead.", used.name))
        return super().unlink()

    @view(id="tax_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("sequence", widget="handle"), ui.field("name"), ui.field("kind"),
            ui.field("rate"), ui.field("amount", optional="hide"), ui.field("included"),
            ui.field("use"), ui.field("company_id", optional="hide"), ui.custom_fields(),
        )  # fmt: skip

    @view(id="tax_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(ui.group(
            ui.group(
                ui.field("name", placeholder="VAT 15%"), ui.field("kind"),
                ui.field("rate", invisible="kind != 'percent'"),
                ui.field("amount", invisible="kind != 'fixed'"),
                ui.field("currency_id", invisible="kind != 'fixed'"),
                ui.field("child_ids", widget="many2many_tags", invisible="kind != 'group'",
                         domain="[('kind', '!=', 'group'), ('id', '!=', id)]",
                         required="kind == 'group'"),
                name="main",
            ),
            ui.group(
                ui.field("use"), ui.field("label", placeholder="The name"),
                ui.field("included", invisible="kind == 'group'"),
                ui.field("in_base", invisible="kind == 'group'"),
                ui.field("sequence"), ui.field("company_id"), ui.field("active"),
                ui.custom_fields(), name="details",
            ),
        )))  # fmt: skip

    @view(id="tax_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name"),
            ui.filter("sale", "Sales", domain=[("use", "!=", "purchase")]),
            ui.filter("purchase", "Purchases", domain=[("use", "!=", "sale")]),
            ui.separator(),
            ui.filter("archived", "Archived", domain=[("active", "=", False)]),
            ui.group_by("use"), ui.group_by("kind"), ui.custom_fields(),
        )  # fmt: skip
