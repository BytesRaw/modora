# SPDX-License-Identifier: Apache-2.0
"""Which taxes apply: those of the product, unless a rule for the customer, the country and the
product says others."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from modora import _, ui, view
from modora.exceptions import ValidationError
from modora.orm import api, fields, models

from .product import KINDS

AREAS = [("any", "Any country"), ("home", "The company's country"), ("abroad", "Other countries"),
         ("some", "Some countries")]  # fmt: skip
CUSTOMERS = [("any", "Anybody"), ("business", "Businesses with a tax ID"),
             ("consumer", "Consumers")]  # fmt: skip


@dataclass(slots=True)
class TaxChoice:
    """The taxes that apply, and the rule that said so (else those of the product)."""

    taxes: Any
    rule: Any


class CatalogTaxRule(models.Model):
    _name = "catalog.tax.rule"
    _description = "Tax rule"
    _custom_fields = True
    _order = "sequence, id"

    name = fields.Char(required=True, help="e.g. Export: no tax")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    use = fields.Selection([("sale", "Sales"), ("purchase", "Purchases")], string="For",
                           default="sale", required=True)  # fmt: skip
    company_id = fields.Many2one("org.company", string="Company", ondelete="restrict",
                                 help="Empty: for all companies.")  # fmt: skip
    contact_id = fields.Many2one("contact.contact", string="Customer or supplier",
                                 ondelete="cascade", index=True,
                                 help="And the people and companies that belong to it.")  # fmt: skip
    customer = fields.Selection(CUSTOMERS, string="Who", default="any", required=True)
    area = fields.Selection(AREAS, string="Where", default="any", required=True,
                            help="The country the goods or the service go to.")  # fmt: skip
    country_ids = fields.Many2many("locale.country", string="Countries")
    kind = fields.Selection(KINDS, string="Kind of product")
    category_id = fields.Many2one("catalog.category", string="Category", ondelete="cascade",
                                  help="Its subcategories included.")  # fmt: skip
    product_id = fields.Many2one("catalog.product", string="Product", ondelete="cascade",
                                 index=True, help="Its variants included.")  # fmt: skip
    tax_ids = fields.Many2many("catalog.tax", string="Taxes that apply",
                               help="Empty: no tax.")  # fmt: skip
    note = fields.Char(string="Text on documents", translate=True, help="e.g. Reverse charge")

    @api.constrains("area", "country_ids")
    def _check_countries(self) -> None:
        for rule in self:
            if rule.area == "some" and not rule.country_ids:
                raise ValidationError(_("%s: choose the countries.", rule.name))

    @api.model
    @api.private
    def _choose(
        self, products: Any, use: str, contact: Any = None, country: Any = None, company: Any = None
    ) -> dict[int, TaxChoice]:
        """The taxes of each of ``products`` for a customer (``use="sale"``) or from a supplier,
        by product id. ``country`` is where it goes, by default that of the contact. The rules
        are read once, whatever the number of products."""
        company = company or self.env.company
        products = products.sudo()
        contact = (contact if contact is not None else self.env["contact.contact"]).sudo()
        country = country or contact.country_id or company.country_id
        field = "sale_tax_ids" if use == "sale" else "purchase_tax_ids"
        rules = self.sudo().with_context(active_test=True).search(
            [("use", "=", use), "|", ("company_id", "=", False), ("company_id", "=", company.id)]
        )  # fmt: skip
        family = set()
        while contact and contact.id not in family:
            family.add(contact.id)
            contact = contact.parent_id
        contacts = self.env["contact.contact"].sudo().browse(sorted(family))
        rules = rules.filtered(
            lambda rule: rule._fits_customer(contacts, country, company)
        )  # fmt: skip
        above = products.mapped("category_id")._ancestors() if rules.mapped("category_id") else {}
        result = {}
        for product in products:
            chain = above.get(product.category_id.id, [])
            rule = next((r for r in rules if r._fits_product(product, chain)), rules.browse())
            taxes = rule.tax_ids if rule else product[field]
            taxes = taxes.filtered(
                lambda t: t.active and (not t.company_id or t.company_id == company)
            )  # fmt: skip
            result[product.id] = TaxChoice(taxes, rule)
        return result

    @api.private
    def _fits_customer(self, contacts: Any, country: Any, company: Any) -> bool:
        if self.contact_id and self.contact_id not in contacts:
            return False
        if self.customer != "any":
            business = any(contact.tax_id for contact in contacts)
            if business != (self.customer == "business"):
                return False
        if self.area == "some":
            return country in self.country_ids
        home = not country or country == company.country_id
        return self.area == "any" or home == (self.area == "home")

    @api.private
    def _fits_product(self, product: Any, categories: Sequence[int]) -> bool:
        return (
            (not self.kind or self.kind == product.kind)
            and (not self.category_id or self.category_id.id in categories)
            and (not self.product_id or self.product_id in (product, product.parent_id))
        )

    @view(id="tax_rule_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("sequence", widget="handle"), ui.field("name"), ui.field("use"),
            ui.field("customer"), ui.field("area"), ui.field("category_id", optional="hide"),
            ui.field("tax_ids", widget="many2many_tags"), ui.field("company_id", optional="hide"),
            ui.custom_fields(),
        )  # fmt: skip

    @view(id="tax_rule_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(
            ui.group(
                ui.group(ui.field("name", placeholder="Export: no tax"), ui.field("use"),
                         ui.field("tax_ids", widget="many2many_tags", placeholder="No tax",
                                  domain="[('use', 'in', [use, 'both'])]"),
                         ui.field("note"), name="main"),
                ui.group(ui.field("sequence"), ui.field("company_id"), ui.field("active"),
                         ui.custom_fields(), name="details"),
            ),
            ui.group(
                ui.group(ui.field("customer"), ui.field("contact_id"), ui.field("area"),
                         ui.field("country_ids", widget="many2many_tags",
                                  invisible="area != 'some'", required="area == 'some'"),
                         name="who"),
                ui.group(ui.field("kind"), ui.field("category_id"), ui.field("product_id"),
                         name="what"),
                string="When it applies", name="when",
            ),
        ))  # fmt: skip

    @view(id="tax_rule_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name"), ui.field("tax_ids"), ui.field("country_ids"),
            ui.filter("archived", "Archived", domain=[("active", "=", False)]),
            ui.group_by("use"), ui.custom_fields(),
        )  # fmt: skip
