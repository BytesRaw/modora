# SPDX-License-Identifier: Apache-2.0
"""Price lists: what a product costs a customer, for a quantity, on a day, in a currency."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from modora import _, ui, view
from modora.exceptions import ValidationError
from modora.orm import api, fields, models
from modora.tools import amounts

METHODS = [("price", "A price"), ("discount", "A discount"), ("margin", "The cost and a margin")]


@dataclass(slots=True)
class PriceRequest:
    """What is priced: ``quantity`` of ``product`` in ``unit`` (by default the product's), with
    the options ``values`` when the variant does not exist yet."""

    product: Any
    quantity: float = 1.0
    unit: Any = None
    values: Any = None


@dataclass(slots=True)
class Price:
    """The price of one unit, the discount in percent, and the rule that gave them (none: the
    price of the product)."""

    price: float
    discount: float
    rule: Any


class _Levels:
    """The rules of a list by what they are about, so that pricing a line looks only at those
    that may fit it: 1,000 lines and 1,000 rules are no million comparisons."""

    __slots__ = ("categories", "everything", "products")

    def __init__(self, rules: Any) -> None:
        self.products: dict[int, list[Any]] = {}
        self.categories: dict[int, list[Any]] = {}
        self.everything: list[Any] = []
        # the largest quantity first; ``rules`` are in their order
        for rule in sorted(rules, key=lambda rule: -rule.min_quantity):
            if rule.product_id:
                self.products.setdefault(rule.product_id.id, []).append(rule)
            elif rule.category_id:
                self.categories.setdefault(rule.category_id.id, []).append(rule)
            else:
                self.everything.append(rule)

    def best(self, product: Any, categories: Sequence[int], count: Any) -> Any:
        """The rule for ``count`` units of ``product``: one about itself, about what it is a
        variant of, about its category, those above it, or everything; ``None`` without one."""
        for level in (
            self.products.get(product.id, ()),
            self.products.get(product.parent_id.id, ()),
            *(self.categories.get(id_, ()) for id_ in categories),
            self.everything,
        ):
            for rule in level:
                if amounts.exact(rule.min_quantity) <= count:
                    return rule
        return None


class CatalogPricelist(models.Model):
    _name = "catalog.pricelist"
    _description = "Price list"
    _custom_fields = True
    _order = "sequence, id"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    currency_id = fields.Many2one("locale.currency", string="Currency", required=True,
                                  default=lambda self: self.env.company.currency_id.id or False,
                                  ondelete="restrict")  # fmt: skip
    company_id = fields.Many2one("org.company", string="Company", ondelete="restrict",
                                 help="Empty: for all companies.")  # fmt: skip
    rule_ids = fields.One2many("catalog.price.rule", "pricelist_id", string="Prices", copy=True)

    @api.model
    @api.private
    def _of(self, contact: Any, company: Any = None) -> Any:
        """The price list of a customer: their own, else that of the company they belong to,
        else the default one of ``company``; it may be none."""
        company = company or self.env.company
        contact, seen = contact.sudo().with_context(allowed_company_ids=company.ids), set()
        while contact and contact.id not in seen:
            found = contact.pricelist_id
            if found.active and (not found.company_id or found.company_id == company):
                return self.browse(found.id)
            seen.add(contact.id)
            contact = contact.parent_id
        found = company.sudo().pricelist_id
        return self.browse(found.id if found.active else [])

    @api.private
    def _prices(
        self, requests: Sequence[PriceRequest], currency: Any = None, day: Any = None
    ) -> list[Price]:
        """The price of each request, in ``currency`` (by default that of the list, or of the
        product without one). The number of queries does not depend on the number of
        requests."""
        day = day or fields.Date.today(self)
        products = self.env["catalog.product"].sudo().browse(
            list(dict.fromkeys(r.product.id for r in requests if r.product))
        )  # fmt: skip
        rules = self.sudo()._rules_for(products, day) if self else self.sudo().rule_ids
        above = products.mapped("category_id")._ancestors() if rules.mapped("category_id") else {}
        levels = _Levels(rules)
        found: list[tuple[Any, float, tuple[Any, Any, Any, Any]]] = []
        for request in requests:
            product = products.browse(request.product.id)
            quantity = request.quantity
            unit = request.unit.sudo() if request.unit else product.unit_id
            ratio = unit._ratio(product.unit_id)  # product's units in one of the line's
            count = amounts.exact(abs(quantity)) * ratio
            best = levels.best(product, above.get(product.category_id.id, []), count)
            base = product._price_with(request.values) if request.values else product.price
            price, discount, of = best._apply(product, base) if best else (
                base, 0.0, product.currency_id
            )  # fmt: skip
            target = currency or self.currency_id or product.currency_id
            found.append((best, discount, (price, ratio, of, target)))
        rates = self._rates_of([entry[2][2] | entry[2][3] for entry in found], day)
        result = []
        for best, discount, (price, ratio, of, target) in found:
            exact = amounts.exact(price) * ratio
            if of != target:
                exact = exact / rates.get(of.id, Decimal(1)) * rates.get(target.id, Decimal(1))
            result.append(Price(target.round(float(exact)), discount,
                                self.env["catalog.price.rule"].browse(best.id if best else [])))  # fmt: skip
        return result

    @api.private
    def _rates_of(self, pairs: Sequence[Any], day: Any) -> dict[int, Decimal]:
        """The rates of the currencies that something is converted between, in one query."""
        ids = {id_ for pair in pairs if len(pair) > 1 for id_ in pair.ids}
        currencies = self.env["locale.currency"].sudo().browse(sorted(ids))
        rates = currencies._rates(self.company_id or self.env.company, day)
        return {id_: amounts.exact(rate) for id_, rate in rates.items()}

    @api.private
    def _rules_for(self, products: Any, day: Any) -> Any:
        """The rules of this list that may give the price of one of ``products`` on ``day``."""
        ids = products.ids + products.mapped("parent_id").ids
        return self.env["catalog.price.rule"].sudo().search([
            ("pricelist_id", "=", self.id),
            "|", ("date_from", "=", False), ("date_from", "<=", day),
            "|", ("date_to", "=", False), ("date_to", ">=", day),
            "|", ("product_id", "=", False), ("product_id", "in", ids),
        ])  # fmt: skip

    @view(id="pricelist_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("sequence", widget="handle"), ui.field("name"),
                       ui.field("currency_id"), ui.field("company_id"), ui.custom_fields())  # fmt: skip

    @view(id="pricelist_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(
            ui.group(
                ui.group(ui.field("name", placeholder="Retailers"), ui.field("currency_id"),
                         name="main"),
                ui.group(ui.field("company_id"), ui.field("active"), ui.custom_fields(),
                         name="details"),
            ),
            ui.field("rule_ids", ui.list(
                ui.field("sequence", widget="handle"), ui.field("product_id"),
                ui.field("category_id", readonly="product_id"), ui.field("min_quantity"),
                ui.field("method"), ui.field("price", readonly="method != 'price'"),
                ui.field("percent", readonly="method == 'price'"),
                ui.field("round_to", optional="hide"),
                ui.field("date_from"), ui.field("date_to"), ui.custom_fields(),
                editable="bottom",
            ), nolabel=True),
        ))  # fmt: skip

    @view(id="pricelist_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name"), ui.field("currency_id"),
            ui.filter("archived", "Archived", domain=[("active", "=", False)]),
            ui.group_by("currency_id"), ui.custom_fields(),
        )  # fmt: skip


class CatalogPriceRule(models.Model):
    _name = "catalog.price.rule"
    _description = "Price rule"
    _custom_fields = True
    _order = "pricelist_id, sequence, id"

    pricelist_id = fields.Many2one("catalog.pricelist", string="Price list", required=True,
                                   ondelete="cascade", index=True)  # fmt: skip
    sequence = fields.Integer(default=10)
    product_id = fields.Many2one("catalog.product", string="Product", ondelete="cascade",
                                 index=True, help="Its variants included.")  # fmt: skip
    category_id = fields.Many2one("catalog.category", string="Category", ondelete="cascade",
                                  help="Its subcategories included.")  # fmt: skip
    min_quantity = fields.Float(string="From quantity", digits=(16, 6),
                                help="In the unit of the product.")  # fmt: skip
    date_from = fields.Date(string="From")
    date_to = fields.Date(string="Until", help="This day included.")
    currency_id = fields.Many2one(related="pricelist_id.currency_id")
    method = fields.Selection(METHODS, string="Gives", default="price", required=True)
    price = fields.Monetary(help="For one unit of the product.")
    percent = fields.Float(string="Percent", digits=(9, 4),
                           help="Off the price of the product, or on top of its cost.")  # fmt: skip
    round_to = fields.Float(string="Round to", digits=(12, 6),
                            help="e.g. 0.5. Empty: the smallest amount of the currency.")  # fmt: skip

    _price_positive = models.Constraint("price >= 0", "A price is not less than zero.")
    _round_positive = models.Constraint("round_to >= 0", "Prices are rounded to more than zero.")
    _period = models.Constraint(
        "date_from IS NULL OR date_to IS NULL OR date_from <= date_to",
        "The period of a price ends before it begins.",
    )

    @api.constrains("method", "percent", "round_to")
    def _check_percent(self) -> None:
        for rule in self:
            if rule.method == "discount" and not 0 <= rule.percent <= 100:
                raise ValidationError(_("A discount is between 0 and 100%."))
            if rule.method == "discount" and rule.round_to:
                raise ValidationError(_("A discount is shown on the line and not rounded."))
            if rule.method == "margin" and rule.percent < -100:
                raise ValidationError(_("A margin is not less than -100%."))

    @api.depends("product_id.name", "category_id.full_name", "method", "percent", "min_quantity",
                 "pricelist_id.name")  # fmt: skip
    def _compute_display_name(self) -> None:
        for rule in self:
            what = rule.product_id.name or rule.category_id.full_name or _("All products")
            text = f"{rule.pricelist_id.name}: {what}"
            if rule.method == "discount":
                text = _("{rule}, {percent}% off", rule=text, percent=f"{rule.percent:g}")
            if rule.min_quantity:
                text = _("{rule}, from {quantity}", rule=text,
                         quantity=f"{rule.min_quantity:g}")  # fmt: skip
            rule.display_name = text

    @api.private
    def _apply(self, product: Any, base: float) -> tuple[float, float, Any]:
        """``(price, discount, currency)`` for one unit of the product; ``base`` is its price."""
        if self.method == "price":
            return self.price, 0.0, self.currency_id
        if self.method == "discount":
            return base, self.percent, product.currency_id
        currency = product.currency_id
        price = amounts.exact(product.cost) * (100 + amounts.exact(self.percent)) / 100
        step = amounts.exact(self.round_to) if self.round_to else currency._step()
        return amounts.round_amount(price, step), 0.0, currency
