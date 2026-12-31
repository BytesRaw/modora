# SPDX-License-Identifier: Apache-2.0
"""The lines of a purchase order: what a supplier answered, what came, and what it cost.

A line of an order also carries what reports ask for, so that sums over years read one table.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from modora import _, ui, view
from modora.exceptions import UserError
from modora.orm import api, fields, models

AFTERWARDS = {"quantity_received", "quantity_billed", "date_received"}
"""What is written on the lines of an order after it went out."""
SEEN_BY = ("company_id", "user_id", "team_id")
"""What the access rules of orders look at."""
STILL = 1e-9


class PurchasingOrderLine(models.Model):
    _name = "purchasing.order.line"
    _inherit = "catalog.line.mixin"
    _description = "Line of a purchase order"
    _document_field = "order_id"
    _custom_fields = True

    order_id = fields.Many2one("purchasing.order", string="Order", required=True, index=True,
                               ondelete="cascade")  # fmt: skip
    request_line_id = fields.Many2one("purchasing.request.line", string="Asked as", index=True,
                                      readonly=True, copy=False, ondelete="set null")  # fmt: skip
    supplier_price_id = fields.Many2one("catalog.supplier", string="Remembered as", readonly=True,
                                        copy=False, ondelete="set null")  # fmt: skip
    supplier_code = fields.Char(related="supplier_price_id.code", string="Their reference")
    days = fields.Integer(string="Days to deliver")
    remark = fields.Char(string="Remark", copy=False, help="What the supplier says about it.")
    no_offer = fields.Boolean(string="Not offered", copy=False,
                              help="The supplier does not have it.")  # fmt: skip
    picked = fields.Boolean(readonly=True, copy=False, help="Chosen in the comparison.")
    left_out = fields.Boolean(copy=False, help="Ordered from somebody else.")

    expected_date = fields.Date(string="Expected on", compute="_compute_expected_date", store=True)
    quantity_received = fields.Float(string="Received", digits=(16, 6), copy=False)
    quantity_missing = fields.Float(string="Still to come", digits=(16, 6), store=True,
                                    compute="_compute_missing")  # fmt: skip
    waiting = fields.Boolean(string="Not all here", compute="_compute_missing", store=True)
    quantity_billed = fields.Float(string="Billed", digits=(16, 6), copy=False)
    date_received = fields.Date(string="Last received on", readonly=True, copy=False)
    days_late = fields.Integer(compute="_compute_days_late", store=True,
                               help="Between the day it was expected and the day it came.")  # fmt: skip
    is_late = fields.Boolean(string="Late", compute="_compute_is_late", search="_search_is_late")

    # ------------------------------------------------------------ for the reports
    date = fields.Date(related="order_id.date_ordered", store=True, string="Ordered on")
    contact_id = fields.Many2one(related="order_id.contact_id", store=True, string="Supplier")
    user_id = fields.Many2one(related="order_id.user_id", store=True, string="Buyer")
    team_id = fields.Many2one(related="order_id.team_id", store=True, string="Team")
    company_id = fields.Many2one(related="order_id.company_id", store=True, string="Company")
    category_id = fields.Many2one(related="product_id.category_id", store=True,
                                  string="Product category")  # fmt: skip
    company_currency_id = fields.Many2one(related="company_id.currency_id",
                                          string="Company currency")  # fmt: skip
    ordered = fields.Boolean(compute="_compute_ordered", store=True,
                             help="Of an order that went out, and in its total.")  # fmt: skip
    spent = fields.Monetary(compute="_compute_spent", store=True,
                            currency_field="company_currency_id",
                            help="Without taxes, in the company's currency at the rate of the "
                                 "day.")  # fmt: skip

    # what was spent on what in a period, and what is still to come, are read from these alone
    _spent_idx = models.Index("date", *SEEN_BY, "product_id", "category_id", "contact_id", "spent",
                              "quantity", where="ordered IS TRUE")  # fmt: skip
    _missing_idx = models.Index("expected_date", *SEEN_BY, where="waiting IS TRUE")
    _days_positive = models.Constraint("days >= 0", "Days to deliver are 0 or more.")

    # ------------------------------------------------------------ computes
    @api.depends("kind", "left_out", "no_offer")
    def _compute_counts(self) -> None:
        for line in self:
            text = line.kind in ("section", "note")
            line.counts = not (text or line.left_out or line.no_offer)

    @api.depends("order_id.state", "counts")
    def _compute_ordered(self) -> None:
        for line in self:
            line.ordered = line.order_id.state == "ordered" and line.counts

    @api.depends("days", "order_id.date_ordered", "order_id.expected_date")
    def _compute_expected_date(self) -> None:
        for line in self:
            order = line.order_id
            by_days = order.date_ordered and line.days
            line.expected_date = order.expected_date or (
                order.date_ordered + timedelta(days=line.days) if by_days else False
            )

    @api.depends("quantity", "quantity_received", "ordered")
    def _compute_missing(self) -> None:
        for line in self:
            left = (line.quantity or 0.0) - (line.quantity_received or 0.0)
            line.waiting = line.ordered and left > STILL
            line.quantity_missing = left if line.waiting else 0.0

    @api.depends("date_received", "expected_date")
    def _compute_days_late(self) -> None:
        for line in self:
            came, expected = line.date_received, line.expected_date
            line.days_late = max(0, (came - expected).days) if came and expected else 0

    @api.depends("quantity_missing", "expected_date")
    def _compute_is_late(self) -> None:
        today = fields.Date.today(self)
        for line in self:
            expected = line.expected_date
            line.is_late = bool(line.quantity_missing and expected and expected < today)

    @api.private
    def _search_is_late(self, operator: str, value: Any) -> list[Any]:
        if operator not in ("=", "!="):
            raise ValueError(f"is_late: operator {operator!r} is not supported")
        today = fields.Date.today(self)
        if bool(value) == (operator == "="):
            return [("waiting", "=", True), ("expected_date", "<", today)]
        return ["|", "|", ("waiting", "=", False), ("expected_date", "=", False),
                ("expected_date", ">=", today)]  # fmt: skip

    @api.depends("untaxed", "counts", "order_id.currency_id", "order_id.company_id.currency_id",
                 "order_id.date", "order_id.date_ordered")  # fmt: skip
    def _compute_spent(self) -> None:
        for line, rate in zip(self, self._company_rates(), strict=True):
            spent = (line.untaxed or 0.0) if line.counts else 0.0
            if rate is not None:
                spent = line.order_id.company_id.currency_id.round(spent * rate)
            line.spent = spent

    @api.depends("price_manual", "supplier_price_id", "product_id")
    def _compute_price_note(self) -> None:
        for line in self:
            if not line.product_id:
                line.price_note = False
            elif line.price_manual:
                line.price_note = _("Typed by hand, or the answer of the supplier")
            elif line.supplier_price_id:
                line.price_note = _("The last price of this supplier")
            else:
                line.price_note = _("The cost of the product: this supplier has no price yet")

    @api.private
    def _offer(self) -> str:
        """Where the price of this line is from: ``given`` by the supplier, ``remembered`` from
        an earlier order, ``refused`` (they do not have it) or ``none``."""
        if self.no_offer:
            return "refused"
        if self.price_manual:
            return "given"
        return "remembered" if self.supplier_price_id else "none"

    @api.private
    def _short(self) -> str:
        """The line in a few words: its product, else the start of its text."""
        return self.product_id.sudo().name or (self.description or "").split("\n")[0][:200]

    # ------------------------------------------------------------ writing
    @api.private
    def _normal(self, vals: dict[str, Any]) -> dict[str, Any]:
        vals = super()._normal(vals)  # type: ignore[misc]
        if vals.get("kind", "product") == "product":
            return vals
        return {**vals, "no_offer": False, "left_out": False, "days": 0}

    def create(self, vals_list: Any) -> Any:
        lines = super().create(vals_list)
        lines.mapped("order_id")._check_open()
        return lines

    def write(self, vals: Any) -> bool:
        if not vals.keys() <= AFTERWARDS:
            self.mapped("order_id")._check_open()
        result = super().write(vals)
        if "order_id" in vals:
            self.mapped("order_id")._check_open()
        if vals.keys() & {"price", "no_offer"}:  # somebody types in what a supplier answered
            asked = self.mapped("order_id").filtered(
                lambda order: (
                    order.state == "asked" or (order.state == "draft" and order.request_id)
                )
            )
            if asked:
                asked._put({"state": "answered"})
        return result

    def unlink(self) -> bool:
        self.mapped("order_id")._check_open()
        return super().unlink()

    @api.constrains("quantity_received", "quantity_billed")
    def _check_done(self) -> None:
        for line in self:
            if min(line.quantity_received or 0.0, line.quantity_billed or 0.0) < 0:
                raise UserError(_("Nothing is received or billed less than zero times."))

    # ------------------------------------------------------------ views
    @view(id="order_line_form", type="form")
    def _view_form(self) -> Any:
        text = "kind != 'product'"
        return ui.form(
            ui.sheet(ui.group(
                ui.group(
                    ui.field("kind"),
                    ui.field("product_id", domain="[('can_buy', '=', True)]", invisible=text),
                    ui.field("option_ids", widget="many2many_tags",
                             domain="[('id', 'in', allowed_option_ids)]",
                             invisible="kind != 'product' or not allowed_option_ids"),
                    ui.field("allowed_option_ids", invisible=True),
                    ui.field("description"), ui.field("remark", invisible=text),
                    ui.field("no_offer", invisible=text), ui.field("left_out", invisible=text),
                    ui.custom_fields(), name="what",
                ),
                ui.group(
                    ui.field("quantity"), ui.field("unit_id"), ui.field("price"),
                    ui.field("price_note", invisible="not price_note"),
                    ui.field("price_manual", invisible=True), ui.field("discount"),
                    ui.field("days"), ui.field("tax_ids", widget="many2many_tags"),
                    ui.field("untaxed"), ui.field("total"),
                    ui.field("expected_date", invisible="not expected_date"),
                    name="price", invisible=text,
                ),
            )),
            string="Line", parent="purchasing.order",
        )  # fmt: skip

    @view(id="order_line_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("expected_date"), ui.field("is_late", widget="badge"),
            ui.field("order_id"), ui.field("contact_id"), ui.field("product_id"),
            ui.field("description", optional="hide"), ui.field("quantity"),
            ui.field("quantity_received", optional="show"), ui.field("quantity_missing"),
            ui.field("unit_id"), ui.field("date", optional="show"),
            ui.field("spent", sum="Spent", optional="show"),
            ui.field("days_late", optional="hide"), ui.field("category_id", optional="hide"),
            ui.field("user_id", widget="many2one_avatar", optional="hide"),
            ui.field("team_id", optional="hide"), ui.field("company_id", optional="hide"),
            ui.custom_fields(),
            default_order="expected_date, id", create=False, delete=False,
        )  # fmt: skip

    @view(id="order_line_pivot", type="pivot")
    def _view_pivot(self) -> Any:
        return ui.pivot(ui.field("contact_id"), ui.field("date", role="column", interval="month"),
                        ui.field("spent", role="measure"))  # fmt: skip

    @view(id="order_line_graph", type="graph")
    def _view_graph(self) -> Any:
        return ui.graph(ui.field("date", interval="month"), ui.field("spent", role="measure"))

    @view(id="order_line_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("product_id"), ui.field("contact_id"), ui.field("order_id"),
            ui.field("category_id"), ui.field("user_id"), ui.field("team_id"), ui.field("date"),
            ui.field("expected_date"), ui.custom_fields(),
            ui.filter("late", "Late", domain=[("is_late", "=", True)]),
            ui.filter("missing", "Still to come", domain=[("waiting", "=", True)]),
            ui.filter("mine", "Mine", domain="[('user_id', '=', uid)]"),
            ui.group_by("contact_id"), ui.group_by("product_id"), ui.group_by("category_id"),
            ui.group_by("user_id"), ui.group_by("team_id"), ui.group_by("date"),
            ui.group_by("expected_date"),
        )  # fmt: skip
