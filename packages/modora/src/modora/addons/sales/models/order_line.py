# SPDX-License-Identifier: Apache-2.0
"""The lines of a quotation: products, optional items, sections and notes.

A line of a product also carries what reports ask for: when it was ordered, by whom, from whom,
and what it brought in the company's currency. Sums over years of orders then read one table.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any

from modora import _, ui, view
from modora.exceptions import UserError
from modora.orm import api, fields, models
from modora.tools import amounts

KINDS = [("product", "Product"), ("section", "Section"), ("note", "Note")]
AFTERWARDS = {"quantity_delivered", "quantity_invoiced"}
"""What is written on the lines of an order after it is sent."""
SEEN_BY = ("company_id", "user_id", "team_id")
"""What the access rules of orders look at."""
COSTS = "catalog.group_products"


class SalesOrderLine(models.Model):
    _name = "sales.order.line"
    _inherit = "catalog.line.mixin"
    _description = "Line of an order"
    _document_field = "order_id"
    _custom_fields = True

    order_id = fields.Many2one("sales.order", string="Order", required=True, ondelete="cascade",
                               index=True)  # fmt: skip
    kind = fields.Selection(KINDS, string="Kind of line", default="product", required=True)
    optional = fields.Boolean(help="Offered beside the rest: in the total once the customer "
                                   "takes it.")  # fmt: skip
    chosen = fields.Boolean(string="Taken", copy=False,
                            help="The customer takes this optional item.")  # fmt: skip
    label = fields.Text(string="Description of the line", compute="_compute_label")
    quantity_delivered = fields.Float(string="Delivered", digits=(16, 6), copy=False)
    quantity_invoiced = fields.Float(string="Invoiced", digits=(16, 6), copy=False)
    cost = fields.Monetary(string="Unit cost", compute="_compute_cost", store=True, groups=COSTS,
                           help="What one costs you, as it was when the line was "
                                "made.")  # fmt: skip
    margin = fields.Monetary(compute="_compute_margin", store=True, groups=COSTS)

    # ------------------------------------------------------------ for the reports
    state = fields.Selection(related="order_id.state", string="Status")
    date = fields.Date(related="order_id.date_confirmed", store=True, string="Ordered on")
    contact_id = fields.Many2one(related="order_id.contact_id", store=True, string="Customer")
    user_id = fields.Many2one(related="order_id.user_id", store=True, string="Salesperson")
    team_id = fields.Many2one(related="order_id.team_id", store=True, string="Team")
    company_id = fields.Many2one(related="order_id.company_id", store=True, string="Company")
    company_currency_id = fields.Many2one(related="company_id.currency_id",
                                          string="Company currency")  # fmt: skip
    sold = fields.Boolean(compute="_compute_sold", store=True,
                          help="Of a confirmed order, and in its total.")  # fmt: skip
    revenue = fields.Monetary(compute="_compute_revenue", store=True,
                              currency_field="company_currency_id",
                              help="Without taxes, in the company's currency at the rate of the "
                                   "day.")  # fmt: skip
    company_margin = fields.Monetary(string="Margin in company currency", store=True,
                                     compute="_compute_revenue", groups=COSTS,
                                     currency_field="company_currency_id")  # fmt: skip

    # what was sold of each product in a period is read from this index alone
    _sold_idx = models.Index("date", *SEEN_BY, "product_id", "contact_id", "revenue",
                             "company_margin", "quantity", where="sold IS TRUE")  # fmt: skip

    # ------------------------------------------------------------ computes
    @api.depends("kind", "optional", "chosen")
    def _compute_counts(self) -> None:
        for line in self:
            line.counts = line.kind == "product" and (not line.optional or bool(line.chosen))

    @api.depends("product_id", "description")
    def _compute_label(self) -> None:
        for line in self:
            name = line.product_id.sudo().name if line.product_id else ""
            line.label = "\n".join(part for part in (name, line.description) if part) or False

    @api.depends("product_id", "unit_id", "order_id.currency_id")
    def _compute_cost(self) -> None:
        """A product's cost in the unit and the currency of the line. It stays as it was when
        the product gets another one."""
        for line in self:
            product = line.product_id.sudo()
            cost = product.cost or 0.0
            if cost and line.unit_id and line.unit_id != product.unit_id:
                step = Decimal(1).scaleb(-6)
                cost = amounts.multiply(cost, line.unit_id._ratio(product.unit_id), step=step)
            currency, order = product.currency_id, line.order_id
            if cost and currency and order.currency_id and currency != order.currency_id:
                cost = currency.convert(cost, order.currency_id, order.company_id, order.date)
            line.cost = cost

    @api.depends("untaxed", "cost", "quantity", "kind")
    def _compute_margin(self) -> None:
        for line in self:
            step = line.currency_id.sudo()._step() if line.currency_id else amounts.CENT
            cost = amounts.multiply(line.sudo().cost or 0.0, line.quantity or 0.0, step=step)
            line.margin = amounts.add([line.untaxed or 0.0, -cost])

    @api.depends("order_id.state", "counts")
    def _compute_sold(self) -> None:
        for line in self:
            line.sold = line.order_id.state == "confirmed" and line.counts

    @api.depends("untaxed", "margin", "order_id.currency_id", "order_id.company_id.currency_id",
                 "order_id.date", "order_id.date_confirmed")  # fmt: skip
    def _compute_revenue(self) -> None:
        """One query for the rates of all the orders of a company and a day."""
        abroad: dict[tuple[Any, Any], list[Any]] = defaultdict(list)
        for line in self:
            order = line.order_id
            if not order.currency_id or order.currency_id == order.company_id.currency_id:
                line.revenue, line.company_margin = line.untaxed, line.sudo().margin
            else:
                abroad[order.company_id, order.date_confirmed or order.date].append(line)
        for (company, day), lines in abroad.items():
            target = company.currency_id
            currencies = target.browse(
                sorted({target.id, *(line.order_id.currency_id.id for line in lines)})
            )
            rates = currencies.sudo()._rates(company, day)
            for line in lines:
                rate = rates.get(target.id, 1.0) / rates.get(line.order_id.currency_id.id, 1.0)
                line.revenue = target.round((line.untaxed or 0.0) * rate)
                line.company_margin = target.round((line.sudo().margin or 0.0) * rate)

    # ------------------------------------------------------------ writing
    @api.private
    def _normal(self, vals: dict[str, Any]) -> dict[str, Any]:
        """A section or a note has a text and nothing else."""
        if vals.get("kind", "product") == "product":
            return vals
        return {**vals, "product_id": False, "unit_id": False, "quantity": 0.0, "price": 0.0,
                "discount": 0.0, "optional": False, "chosen": False,
                "tax_ids": [("set", 0, [])]}  # fmt: skip

    def create(self, vals_list: Any) -> Any:
        rows = [self._normal(dict(vals)) for vals in vals_list]
        bare = [vals for vals in rows if vals.get("product_id") and "description" not in vals]
        products = self.env["catalog.product"].browse([vals["product_id"] for vals in bare])
        for vals, product in zip(bare, products, strict=True):  # read together
            vals["description"] = product.description
        lines = super().create(rows)
        lines.mapped("order_id")._check_open()
        return lines

    def write(self, vals: Any) -> bool:
        vals = self._normal(dict(vals))
        if not vals.keys() <= AFTERWARDS:
            self.mapped("order_id")._check_open()
        result = super().write(vals)
        if "order_id" in vals:
            self.mapped("order_id")._check_open()
        return result

    def unlink(self) -> bool:
        self.mapped("order_id")._check_open()
        return super().unlink()

    @api.constrains("quantity_delivered", "quantity_invoiced")
    def _check_done(self) -> None:
        for line in self:
            if min(line.quantity_delivered or 0.0, line.quantity_invoiced or 0.0) < 0:
                raise UserError(_("Nothing is delivered or invoiced less than zero times."))

    @api.onchange("kind")
    def _onchange_kind(self) -> None:
        if self.kind != "product":
            self.product_id = self.product_id.browse()
            self.quantity = self.price = 0.0

    # ------------------------------------------------------------ views
    @view(id="order_line_form", type="form")
    def _view_form(self) -> Any:
        product = "kind != 'product'"
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(
                        ui.field("kind"),
                        ui.field("product_id", domain="[('can_sell', '=', True)]",
                                 invisible=product),
                        ui.field("option_ids", widget="many2many_tags",
                                 domain="[('id', 'in', allowed_option_ids)]",
                                 invisible="kind != 'product' or not allowed_option_ids"),
                        ui.field("allowed_option_ids", invisible=True),
                        ui.field("description"),
                        ui.field("optional", invisible=product),
                        ui.field("chosen", invisible="not optional"),
                        ui.custom_fields(),
                        name="what",
                    ),
                    ui.group(
                        ui.field("quantity"), ui.field("unit_id"), ui.field("price"),
                        ui.field("price_note", invisible="not price_note"),
                        ui.field("price_manual", invisible=True),
                        ui.field("discount"), ui.field("tax_ids", widget="many2many_tags"),
                        ui.field("untaxed"), ui.field("total"),
                        ui.field("cost"), ui.field("margin"),
                        name="price", invisible=product,
                    ),
                ),
            ),
            string="Line", parent="sales.order",
        )  # fmt: skip

    @view(id="order_line_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("date"), ui.field("order_id"), ui.field("contact_id"),
            ui.field("product_id"), ui.field("description", optional="hide"),
            ui.field("quantity"), ui.field("unit_id"), ui.field("price", optional="hide"),
            ui.field("revenue", sum="Revenue"), ui.field("company_margin", sum="Margin"),
            ui.field("user_id", widget="many2one_avatar"), ui.field("team_id", optional="hide"),
            ui.field("company_id", optional="hide"), ui.custom_fields(),
            default_order="date desc, id desc", create=False, delete=False,
        )  # fmt: skip

    @view(id="order_line_pivot", type="pivot")
    def _view_pivot(self) -> Any:
        return ui.pivot(ui.field("product_id"), ui.field("date", role="column", interval="month"),
                        ui.field("revenue", role="measure"))  # fmt: skip

    @view(id="order_line_graph", type="graph")
    def _view_graph(self) -> Any:
        return ui.graph(ui.field("date", interval="month"), ui.field("revenue", role="measure"))

    @view(id="order_line_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("product_id"), ui.field("contact_id"), ui.field("order_id"),
            ui.field("user_id"), ui.field("team_id"), ui.field("date"), ui.custom_fields(),
            ui.filter("sold", "Sold", domain=[("sold", "=", True)]),
            ui.filter("mine", "Mine", domain="[('user_id', '=', uid)]"),
            ui.group_by("product_id"), ui.group_by("contact_id"), ui.group_by("user_id"),
            ui.group_by("team_id"), ui.group_by("date"),
        )  # fmt: skip
