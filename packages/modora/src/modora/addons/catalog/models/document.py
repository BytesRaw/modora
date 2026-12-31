# SPDX-License-Identifier: Apache-2.0
"""What every document with prices is made of: quotations, orders, invoices.

A document model inherits ``catalog.document.mixin`` and has ``line_ids``; its lines inherit
``catalog.line.mixin`` and name their link to it in ``_document_field``. Prices, taxes and
totals then follow from the customer, the products and the quantities::

    class SaleOrder(models.Model):
        _name = "sales.order"
        _inherit = "catalog.document.mixin"
        line_ids = fields.One2many("sales.order.line", "order_id")

    class SaleOrderLine(models.Model):
        _name = "sales.order.line"
        _inherit = "catalog.line.mixin"
        _document_field = "order_id"
        order_id = fields.Many2one("sales.order", required=True, ondelete="cascade")
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, ClassVar

from modora import _
from modora.exceptions import UserError
from modora.orm import Command, api, fields, models
from modora.tools import amounts
from modora.tools.formatting import format_amount

from .pricelist import PriceRequest

REPRICED = ("product_id", "option_ids", "quantity", "unit_id")
"""A change of these gives a line its price again."""


def _through(field: str, *paths: str) -> Any:
    """The paths a compute reads through ``field``, which the mixins themselves lack; ``field``
    may be the name of the class attribute that names it."""

    def of(model: Any) -> list[str]:
        name = getattr(model, field) if field.startswith("_") else field
        return [f"{name}.{path}" for path in paths] if name in model._fields else []

    return of


class CatalogDocumentMixin(models.AbstractModel):
    _name = "catalog.document.mixin"
    _description = "Document with prices"

    _tax_use: ClassVar[str] = "sale"
    """Which taxes of a product it takes: ``sale`` or ``purchase``."""

    contact_id = fields.Many2one("contact.contact", string="Customer", ondelete="restrict",
                                 index=True)  # fmt: skip
    date = fields.Date(default=fields.Date.today, required=True)
    company_id = fields.Many2one("org.company", string="Company", required=True,
                                 default=lambda self: self.env.company.id or False,
                                 ondelete="restrict")  # fmt: skip
    currency_id = fields.Many2one("locale.currency", string="Currency", required=True,
                                  default=lambda self: self.env.company.currency_id.id or False,
                                  ondelete="restrict")  # fmt: skip
    pricelist_id = fields.Many2one("catalog.pricelist", string="Price list", ondelete="restrict",
                                   groups="catalog.group_pricelists")  # fmt: skip
    untaxed = fields.Monetary(string="Without taxes", compute="_compute_totals", store=True)
    tax_amount = fields.Monetary(string="Taxes", compute="_compute_totals", store=True)
    total = fields.Monetary(compute="_compute_totals", store=True)
    tax_summary = fields.Char(string="Which taxes", compute="_compute_tax_summary")

    @api.depends(_through("line_ids", "untaxed", "total", "counts"))
    def _compute_totals(self) -> None:
        for document in self:
            lines = document.line_ids.filtered("counts")
            document.untaxed = amounts.add(lines.mapped("untaxed"))
            document.total = amounts.add(lines.mapped("total"))
            document.tax_amount = amounts.add([document.total, -document.untaxed])

    @api.depends(_through("line_ids", "total", "tax_ids", "counts"))
    def _compute_tax_summary(self) -> None:
        for document in self:
            found = document._taxes().taxes if document.currency_id else {}
            taxes = self.env["catalog.tax"].sudo().browse(list(found))
            document.tax_summary = ", ".join(
                f"{tax.label or tax.name}: "
                f"{format_amount(found[tax.id], document.currency_id.sudo(), self.env.lang)}"
                for tax in taxes
            )

    @api.private
    def _taxes(self, given: Any = None) -> amounts.Taxes:
        """What the document comes to, tax by tax (:func:`modora.tools.amounts.compute_taxes`):
        its lines that count, or the ``given`` ones alone."""
        self.ensure_one()
        currency = self.currency_id.sudo()
        exact: dict[tuple[int, ...], tuple[amounts.Tax, ...]] = {}
        lines = []
        for line in self.line_ids.filtered("counts") if given is None else given:
            key = tuple(line.tax_ids.ids)
            if key not in exact:
                exact[key] = line.tax_ids._exact(currency, self.date)
            lines.append(amounts.Line(line.price or 0.0, line.quantity or 0.0,
                                      line.discount or 0.0, exact[key]))  # fmt: skip
        return amounts.compute_taxes(lines, currency._step() if currency else amounts.CENT)

    # ------------------------------------------------------------ prices
    @api.private
    def _fill_lines(self, lines: Any, again: bool = False) -> None:
        """Give ``lines`` of this document their unit, price, discount and taxes. Prices typed
        by somebody stay, unless ``again``. One pricing for all of them."""
        self.ensure_one()
        lines = lines.filtered("product_id")
        if not lines:
            return
        self._use_units(lines)
        choices = self.env["catalog.tax.rule"]._choose(
            lines.mapped("product_id"), self._tax_use, self.contact_id, self._tax_country(), self.company_id
        )  # fmt: skip
        self._write_lines(lines, [
            {"tax_ids": [Command.set(choices[line.product_id.id].taxes.ids)],
             "tax_rule_id": choices[line.product_id.id].rule.id or False}
            for line in lines
        ])  # fmt: skip
        priced = lines if again else lines.filtered(lambda line: not line.price_manual)
        self._write_lines(priced, [
            {"price": price, "discount": discount, "price_rule_id": rule.id or False,
             "price_manual": False}
            for price, discount, rule in self._prices_of(priced)
        ])  # fmt: skip

    @api.private
    def _use_units(self, lines: Any) -> None:
        """Lines without a unit, or with one their product is not counted in, take its unit."""
        other = lines.filtered(
            lambda line: not line.unit_id or line.unit_id._root() != line.product_id.unit_id._root()
        )
        self._write_lines(other, [{"unit_id": line.product_id.unit_id.id} for line in other])

    @api.private
    def _write_lines(self, lines: Any, values: list[dict[str, Any]]) -> None:
        """What was worked out for each line. Who may write the document gets it, also in the
        fields that only show why."""
        if lines:
            lines.sudo()._write_each(values)

    @api.private
    def _tax_country(self) -> Any:
        """Where it goes, for the taxes; ``None``: the country of the contact."""
        return None

    @api.private
    def _prices_of(self, lines: Any) -> list[tuple[float, float, Any]]:
        """``(price, discount, rule)`` of each line. Documents of purchases answer with the
        prices of the supplier."""
        pricelist = self.sudo().pricelist_id or self.env["catalog.pricelist"]
        requests = [PriceRequest(line.product_id, line.quantity, line.unit_id, line.option_ids)
                    for line in lines]  # fmt: skip
        prices = pricelist._prices(requests, self.currency_id, self.date)
        found = []
        step = self.currency_id.sudo()._step()
        for line, price in zip(lines, prices, strict=True):
            amount = price.price
            own = line.product_id.sudo().sale_tax_ids
            # the taxes of the product are in its price, and others apply
            if own != line.tax_ids and any(tax.included for tax in own._flat()):
                kept = line.tax_ids._flat()
                gone = own._flat().filtered(lambda tax, kept=kept: tax not in kept)
                amount = amounts.price_without(
                    amount, gone._exact(self.currency_id, self.date), step
                )
            found.append((amount, price.discount, price.rule))
        return found

    @api.onchange("contact_id")
    def _onchange_contact(self) -> None:
        self._take_pricelist()
        self._fill_lines(self.line_ids)

    @api.onchange("pricelist_id")
    def _onchange_pricelist(self) -> None:
        pricelist = self.sudo().pricelist_id
        if pricelist:
            self.currency_id = pricelist.currency_id
        self._fill_lines(self.line_ids)

    @api.onchange("date", "currency_id", "company_id")
    def _onchange_pricing(self) -> None:
        self._fill_lines(self.line_ids)

    @api.private
    def _take_pricelist(self) -> None:
        """The price list of the customer, and its currency."""
        pricelist = self.env["catalog.pricelist"]._of(self.contact_id, self.company_id)
        self.sudo().pricelist_id = pricelist
        if pricelist:
            self.currency_id = pricelist.sudo().currency_id

    def create(self, vals_list: Any) -> Any:
        """A document that names a customer and no price list takes that of the customer."""
        rows = [dict(vals) for vals in vals_list]
        documents = super().create(rows)
        for document, vals in zip(documents, rows, strict=True):
            if document.contact_id and "pricelist_id" not in vals:
                pricelist = self.env["catalog.pricelist"]._of(
                    document.contact_id, document.company_id
                )
                if pricelist and pricelist != document.sudo().pricelist_id:
                    values: dict[str, Any] = {"pricelist_id": pricelist.id}
                    if "currency_id" not in vals:
                        values["currency_id"] = pricelist.sudo().currency_id.id
                    document.sudo()._write_each([values])
                    document._fill_lines(document.line_ids)
        return documents

    def write(self, vals: dict[str, Any]) -> bool:
        """Lines follow a change of who, when or in which currency."""
        result = super().write(vals)
        if not vals.keys().isdisjoint(("contact_id", "date", "currency_id", "pricelist_id",
                                       "company_id")):  # fmt: skip
            for document in self:
                document._fill_lines(document.line_ids)
        return result

    def action_update_prices(self) -> bool:
        """Price all lines again, those with a price somebody typed too."""
        self.check_access("write")
        for document in self:
            document._fill_lines(document.line_ids, again=True)
        return True


class CatalogLineMixin(models.AbstractModel):
    _name = "catalog.line.mixin"
    _description = "Line of a document with prices"
    _order = "sequence, id"

    _document_field: ClassVar[str] = "document_id"

    sequence = fields.Integer(default=10)
    product_id = fields.Many2one("catalog.product", string="Product", ondelete="restrict",
                                 index=True)  # fmt: skip
    option_ids = fields.Many2many("catalog.attribute.value", string="Options",
                                  groups="catalog.group_variants",
                                  help="Of a product with variants.")  # fmt: skip
    description = fields.Text()
    quantity = fields.Float(default=1.0, digits=(16, 6))
    unit_id = fields.Many2one("catalog.unit", string="Unit", ondelete="restrict")
    currency_id = fields.Many2one("locale.currency", string="Currency",
                                  compute="_compute_currency_id")  # fmt: skip
    price = fields.Monetary(string="Unit price")
    price_manual = fields.Boolean(string="Price typed by hand")
    price_rule_id = fields.Many2one("catalog.price.rule", string="Price rule", readonly=True,
                                    ondelete="set null")  # fmt: skip
    discount = fields.Float(string="Discount (%)", digits=(9, 4))
    tax_ids = fields.Many2many("catalog.tax", string="Taxes")
    tax_rule_id = fields.Many2one("catalog.tax.rule", string="Tax rule", readonly=True,
                                  ondelete="set null")  # fmt: skip
    price_note = fields.Char(string="Why this price", compute="_compute_price_note")
    counts = fields.Boolean(string="In the total", compute="_compute_counts")
    allowed_option_ids = fields.Many2many("catalog.attribute.value",
                                          compute="_compute_allowed_option_ids")  # fmt: skip
    untaxed = fields.Monetary(string="Without taxes", compute="_compute_amounts", store=True)
    tax_amount = fields.Monetary(string="Tax", compute="_compute_amounts", store=True)
    total = fields.Monetary(compute="_compute_amounts", store=True)

    _discount_range = models.Constraint(
        "discount >= 0 AND discount <= 100", "A discount is between 0 and 100%."
    )

    @api.private
    def _document(self) -> Any:
        return self.mapped(self._document_field)

    @api.depends(_through("_document_field", "currency_id"))
    def _compute_currency_id(self) -> None:
        for line in self:
            line.currency_id = line._document().currency_id

    def _compute_counts(self) -> None:
        """Whether a line adds to the total of its document. Documents with other lines, such
        as headings and options nobody has chosen, say here which ones do."""
        for line in self:
            line.counts = True

    @api.depends("product_id")
    def _compute_allowed_option_ids(self) -> None:
        for line in self:
            line.allowed_option_ids = line.product_id.sudo().mapped("attribute_ids.value_ids")

    @api.depends(_through(
        "_document_field", "currency_id", "date", "line_ids.price", "line_ids.quantity",
        "line_ids.discount", "line_ids.tax_ids", "line_ids.counts",
    ))  # fmt: skip
    def _compute_amounts(self) -> None:
        """A tax is rounded for the document and shared out over its lines, so the lines of a
        document are computed together, and those outside the total each alone."""
        for document in self._document():
            counted = document.line_ids.filtered("counts")
            for lines in (counted, *(document.line_ids - counted)):
                found = document._taxes(lines)
                for line, taxed in zip(lines, found.lines, strict=True):
                    line.untaxed, line.total = taxed.untaxed, taxed.total
                    line.tax_amount = amounts.add(taxed.taxes.values())
        for line in self.filtered(lambda line: not line._document()):
            line.untaxed = line.tax_amount = line.total = 0.0

    @api.depends("price_rule_id", "tax_rule_id", "price_manual", "product_id")
    def _compute_price_note(self) -> None:
        for line in self:
            if not line.product_id:
                line.price_note = False
                continue
            if line.price_manual:
                note = _("Typed by hand")
            elif line.price_rule_id:
                note = line.price_rule_id.sudo().display_name
            else:
                note = _("The price of the product")
            tax_rule = line.tax_rule_id.sudo()
            line.price_note = f"{note}; {tax_rule.name}" if tax_rule else note

    @api.onchange("product_id")
    def _onchange_product(self) -> None:
        self.unit_id = self.product_id.unit_id
        self.description = self.product_id.description
        if "option_ids" in self._fields:
            self.sudo().option_ids = self.option_ids.browse()
        self.price_manual = False
        self._price_again()

    @api.onchange("quantity", "unit_id", "option_ids")
    def _price_again(self) -> None:
        document = self._document()
        if document:
            document._fill_lines(self)

    @api.onchange("price")
    def _onchange_price(self) -> None:
        self.price_manual = True
        self.price_rule_id = self.price_rule_id.browse()

    # ------------------------------------------------------------ writing
    def create(self, vals_list: Any) -> Any:
        """Lines without a price get theirs; those that choose options get their variant."""
        rows = [dict(vals) for vals in vals_list]
        for vals in rows:
            if vals.get("price") is not None and "price_manual" not in vals:
                vals["price_manual"] = not vals.get("price_rule_id")
        lines = super().create(rows)
        lines._use_variants()
        waiting = lines.browse([
            line.id for line, vals in zip(lines, rows, strict=True)
            if line.product_id and ("price" not in vals or "tax_ids" not in vals)
        ])  # fmt: skip
        waiting._fill()
        return lines

    def write(self, vals: dict[str, Any]) -> bool:
        if vals.get("price") is not None and "price_manual" not in vals:
            vals = {**vals, "price_manual": True, "price_rule_id": False}
        result = super().write(vals)
        if "product_id" in vals or "option_ids" in vals:
            self._use_variants()
        if "price" not in vals and not vals.keys().isdisjoint(REPRICED):
            self._fill()
        return result

    @api.private
    def _fill(self) -> None:
        by_document: dict[Any, list[int]] = defaultdict(list)
        for line in self:
            by_document[line._document()].append(line.id)
        for document, ids in by_document.items():
            if document:
                document._fill_lines(self.browse(ids))

    @api.private
    def _use_variants(self) -> None:
        """Lines of a product with options are about the variant they chose, which is made when
        nobody used it before."""
        lines = self.sudo().filtered(lambda line: line.product_id.has_options)
        if not lines:
            return
        variants = lines.mapped("product_id")._variants(
            [(line.product_id, line.option_ids) for line in lines]
        )
        lines._write_each([{"product_id": variant.id} for variant in variants])

    @api.constrains("product_id")
    def _check_company(self) -> None:
        for line in self:
            company = line.product_id.sudo().company_id
            if company and company != line._document().company_id:
                raise UserError(
                    _("{product} belongs to {company}.",
                      product=line.product_id.name, company=company.name)
                )  # fmt: skip
