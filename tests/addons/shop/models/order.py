# SPDX-License-Identifier: Apache-2.0
"""Shop orders and their lines (ARCHITECTURE §4.1).

An order starts as a draft named ``New``; saving it takes the next ``SO00001`` number of the
``shop.order`` sequence (one sequence update per batch). Confirming it checks it has lines and
queues a job that posts the confirmation email with the printed order attached to the order's
chatter; posting it queues its sending, by another job.
"""

from __future__ import annotations

from typing import Any

from modora import _, api, fields, models, report, ui, view
from modora.exceptions import UserError, ValidationError

STATES = [
    ("draft", "Draft"),
    ("confirmed", "Confirmed"),
    ("done", "Done"),
    ("cancelled", "Cancelled"),
]


def _default_currency(model: Any) -> Any:
    company = model.env.company
    return company.currency_id.id if company and "currency_id" in company._fields else False


def _default_company(model: Any) -> Any:
    return model.env.company.id or False


class ShopOrder(models.Model):
    _name = "shop.order"
    _search_fields = ("name",)
    _custom_fields = True
    _inherit = "mail.thread"  # with _name: a new model using the mixin
    _description = "Shop order"
    _order = "date desc, id desc"

    name = fields.Char(string="Reference", required=True, default="New", index=True, copy=False)
    date = fields.Datetime(string="Order date", default=fields.Datetime.now, required=True)
    customer_id = fields.Many2one("contact.contact", string="Customer", required=True,
                                  ondelete="restrict", index=True, tracking=True)  # fmt: skip
    company_id = fields.Many2one("org.company", string="Company", default=_default_company,
                                 required=True, ondelete="restrict")  # fmt: skip
    currency_id = fields.Many2one("locale.currency", string="Currency", default=_default_currency,
                                  ondelete="restrict")  # fmt: skip
    line_ids = fields.One2many("shop.order.line", "order_id", string="Lines", copy=True)
    customer_order_count = fields.Integer(related="customer_id.order_count",
                                          string="Orders of the customer")  # fmt: skip
    state = fields.Selection(STATES, string="Status", default="draft", required=True, index=True,
                             tracking=True)  # fmt: skip
    note = fields.Text(string="Notes")
    amount_total = fields.Monetary(string="Total", compute="_compute_amount_total", store=True,
                                   currency_field="currency_id")  # fmt: skip
    line_count = fields.Integer(string="Lines", compute="_compute_amount_total", store=True)

    _date_id_idx = models.Index("date", "id")  # the list order (_order): read, never sorted
    # the dashboard's sums and counts of a period are read from this index alone
    _date_state_total_idx = models.Index("date", "state", "amount_total")

    @api.depends("line_ids.subtotal")
    def _compute_amount_total(self) -> None:
        for order in self:  # batch: self is every order to recompute
            order.amount_total = sum(order.line_ids.mapped("subtotal"))
            order.line_count = len(order.line_ids)

    @api.constrains("state", "line_ids")
    def _check_lines(self) -> None:
        for order in self.filtered(lambda o: o.state == "confirmed" and not o.line_ids):
            raise ValidationError(_("Order %s has no lines.", order.name))

    def create(self, vals_list: list[dict[str, Any]]) -> Any:  # a list: create is batch
        unnamed = [vals for vals in vals_list if not vals.get("name") or vals["name"] == "New"]
        if unnamed:  # one sequence update for the whole batch
            numbers = self.env["sys.sequence"].sudo().next_many_by_code("shop.order", len(unnamed))
            for vals, number in zip(unnamed, numbers, strict=True):
                vals["name"] = number
        return super().create(vals_list)

    @api.onchange("customer_id")
    def _onchange_customer(self) -> None:
        if self.customer_id and not self.note and self.customer_id.comment:
            self.note = self.customer_id.comment

    # ------------------------------------------------------------ workflow
    @api.tool(confirm=True)
    @api.batch_action("Confirm", icon="check", sequence=1)
    def action_confirm(self) -> bool:
        """Confirm draft orders and email their customers the confirmation (by a job)."""
        for order in self:
            if order.state != "draft":
                raise UserError(_("Only draft orders can be confirmed (%s is not).", order.name))
        self.write({"state": "confirmed"})
        self._subscribe({order.id: order.customer_id.ids for order in self})  # customers follow
        # the email and its PDF are rendered by a job worker: confirming stays fast
        self.with_delay(
            queue="mail", priority=15, description="Send order confirmations"
        )._send_confirmation()
        return True

    @api.private
    def _send_confirmation(self) -> bool:
        """Post the confirmation email (template + printed order) of confirmed orders."""
        for order in self.filtered(lambda o: o.state in ("confirmed", "done")):
            order.message_post_with_template("shop.mail_order_confirmation")
        return True

    @api.tool(confirm=True)
    @api.batch_action("Mark as done", icon="box", sequence=2)
    def action_done(self) -> bool:
        """Mark confirmed orders as delivered."""
        if any(order.state != "confirmed" for order in self):
            raise UserError(_("Only confirmed orders can be marked done."))
        self.write({"state": "done"})
        self._message_log(_("Order delivered."))
        return True

    @api.tool(confirm=True)
    @api.batch_action("Cancel orders", icon="close", confirm="Cancel these orders?", sequence=3)
    def action_cancel(self) -> bool:
        """Cancel orders that are not done yet."""
        if any(order.state == "done" for order in self):
            raise UserError(_("Delivered orders cannot be cancelled."))
        self.write({"state": "cancelled"})
        self._message_log(_("Order cancelled."))
        return True

    def action_draft(self) -> bool:
        """Back to draft (cancelled orders)."""
        if any(order.state != "cancelled" for order in self):
            raise UserError(_("Only cancelled orders can be reset to draft."))
        self.write({"state": "draft"})
        return True

    @api.readonly
    def action_view_customer(self) -> dict[str, Any]:
        """Open the order's customer."""
        self.ensure_one()
        action = self.env["sys.action"].load_action("shop.action_customers")
        return {**action, "res_id": self.customer_id.id}

    @api.batch_action("Print", icon="print", access="read", sequence=4)
    @api.readonly
    def action_print(self) -> dict[str, Any]:
        """The client action printing the orders."""
        return {"type": "report", "report": "shop.report_order", "res_ids": self.ids}

    @api.private
    def _message_log(self, text: str) -> None:
        from modora.tools.html import text_to_html

        for order in self:
            order._message_post(body_html=text_to_html(text), message_type="notification")

    # ------------------------------------------------------------ report
    @api.private
    def _report_totals(self) -> list[str]:
        """The fields the printed order totals (modules add theirs, e.g. a discount)."""
        return ["amount_total"]

    def _compute_display_name(self) -> None:
        for order in self:
            order.display_name = order.name or ""

    @view(id="order_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("name"), ui.field("date"), ui.field("customer_id"),
            ui.field("line_count", optional="hide"),
            ui.field("amount_total", sum="Total"),
            ui.field("state", widget="badge"), ui.custom_fields(),
        )  # fmt: skip

    @view(id="order_kanban", type="kanban")
    def _view_kanban(self) -> Any:
        return ui.kanban(
            ui.div(ui.field("name"), class_="md-card-title"),
            ui.div(ui.field("customer_id"), ui.field("amount_total"), class_="md-card-meta"),
            default_group_by="state",
            sum="amount_total",
            progress="state",
            quick_create=False,
        )

    @view(id="order_pivot", type="pivot")
    def _view_pivot(self) -> Any:
        return ui.pivot(
            ui.field("customer_id"),
            ui.field("date", role="column", interval="month"),
            ui.field("amount_total", role="measure"),
        )

    @view(id="order_graph", type="graph")
    def _view_graph(self) -> Any:
        return ui.graph(
            ui.field("date", interval="month"),
            ui.field("state"),
            ui.field("amount_total", role="measure"),
        )

    @view(id="order_calendar", type="calendar")
    def _view_calendar(self) -> Any:
        return ui.calendar(
            ui.field("customer_id"),
            ui.field("amount_total"),
            ui.field("state", widget="badge", filter=True),
            date_start="date",
            color="state",
            quick_create=False,  # an order needs its customer, not a name
        )

    @view(id="order_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(
                ui.button("action_confirm", string="Confirm", class_="md-primary",
                          invisible="state != 'draft'"),
                ui.button("action_done", string="Mark done", invisible="state != 'confirmed'"),
                ui.button("action_cancel", string="Cancel", confirm="Cancel this order?",
                          invisible="state in ('done', 'cancelled')"),
                ui.button("action_draft", string="Reset to draft",
                          invisible="state != 'cancelled'"),
                ui.field("state", widget="statusbar"),
            ),
            ui.sheet(
                ui.stat_buttons(
                    ui.stat_button("shop.action_customer_orders_of_order", type="action",
                                   string="Customer's orders", icon="cart",
                                   count="customer_order_count", invisible="not customer_id"),
                    ui.stat_button("action_view_customer", string="Customer", icon="user",
                                   invisible="not customer_id"),
                ),
                ui.group(
                    ui.group(ui.field("name", readonly=True),
                             ui.field("customer_id", readonly="state != 'draft'"), ui.custom_fields(),
                             name="main"),
                    ui.group(ui.field("date", readonly="state != 'draft'"),
                             ui.field("currency_id", readonly="state != 'draft'"),
                             ui.field("amount_total"), name="totals"),
                ),
                ui.notebook(
                    ui.page("Lines",
                        ui.field("line_ids",
                            ui.list(ui.field("sequence", widget="handle"), ui.field("product"),
                                    ui.field("quantity"), ui.field("price"),
                                    ui.field("subtotal", sum="Total"), ui.custom_fields(), editable="bottom"),
                            ui.kanban(
                                ui.div(ui.field("product"), class_="md-card-title"),
                                ui.div(ui.field("quantity"), ui.field("subtotal"),
                                       class_="md-card-meta"),
                                ui.field("note", invisible="not note"),
                            ),
                            mode="list,kanban", readonly="state != 'draft'", nolabel=True),
                        name="lines"),
                    ui.page("Notes", ui.field("note", nolabel=True), name="notes"),
                ),
            ),
            ui.chatter(),
        )  # fmt: skip

    @view(id="order_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name"), ui.field("customer_id"),
            ui.filter("draft", "Draft", domain=[("state", "=", "draft")]),
            ui.filter("confirmed", "Confirmed", domain=[("state", "=", "confirmed")]),
            ui.separator(),
            ui.filter("done", "Done", domain=[("state", "=", "done")]),
            ui.filter("my_activities", "My activities",
                      domain="[('activity_user_ids', 'in', [uid])]"),
            ui.group_by("customer_id"),
            ui.group_by("state"), ui.custom_fields(),
        )  # fmt: skip

    @view(id="order_dashboard", type="dashboard")
    def _view_dashboard(self) -> Any:
        sold = [("state", "!=", "draft")]
        return ui.dashboard(
            ui.kpi("Revenue this month", name="revenue_this_month",
                   measure="amount_total", date="date", domain=sold),
            ui.kpi("Orders this month", name="orders_this_month",
                   date="date", domain=sold),
            ui.kpi("Average order", name="average_order",
                   measure="amount_total", aggregate="avg", date="date",
                   domain=sold),
            ui.kpi("Drafts this week", name="drafts_this_week",
                   date="date", period="week", good="down",
                   domain=[("state", "=", "draft")]),
            ui.tile("Revenue by month",
                    ui.graph(ui.field("date"), ui.field("amount_total", role="measure")),
                    domain=sold, date="date", last="6 months", width=2, name="by_month"),
            ui.tile("Orders by status",
                    ui.graph(ui.field("date", interval="week"), ui.field("state")),
                    date="date", last="8 weeks", width=2, name="by_status"),
            ui.tile("Status by month",
                    ui.pivot(ui.field("state", role="row"), ui.field("date", role="column"),
                             ui.field("amount_total", role="measure")),
                    date="date", last="3 months", width=2, name="status_by_month"),
            ui.tile("Latest orders",
                    ui.list(ui.field("name"), ui.field("customer_id"), ui.field("amount_total"), ui.custom_fields(),
                            limit=5, default_order="date desc, id desc"),
                    width=2, name="latest"),
        )  # fmt: skip

    @view(id="order_activity", type="activity")
    def _view_activity(self) -> Any:
        return ui.activity(ui.field("customer_id"))

    @report(id="report_order", name="Order",
            filename=lambda orders: f"Order-{orders.name}.pdf")  # fmt: skip
    def report_order(self) -> Any:
        return report.document(
            report.header(report.columns(report.company_logo(), report.address(self.env.company))),
            report.footer(report.page_number()),
            report.for_each(self, lambda order: report.page(
                report.columns(
                    report.address(order.customer_id),
                    report.fields(order, ["name", "date", "state"]),
                ),
                report.spacer(6),
                report.title(f"Order {order.name}"),
                report.table(order.line_ids, cols=["product", "quantity", "price", "subtotal"]),
                report.totals(order, order._report_totals()),
                report.text(order.note) if order.note else None,
            )),
        )  # fmt: skip


class ShopOrderLine(models.Model):
    _name = "shop.order.line"
    _description = "Shop order line"
    _custom_fields = True
    _order = "order_id, sequence, id"

    order_id = fields.Many2one("shop.order", string="Order", required=True, ondelete="cascade",
                               index=True)  # fmt: skip
    sequence = fields.Integer(default=10)
    product = fields.Char(required=True)
    quantity = fields.Float(default=1.0, digits=(16, 2))
    price = fields.Monetary(string="Unit price", currency_field="currency_id")
    currency_id = fields.Many2one(related="order_id.currency_id")
    subtotal = fields.Monetary(
        compute="_compute_subtotal", store=True, currency_field="currency_id"
    )

    note = fields.Text(string="Notes")
    delivery_ids = fields.One2many("shop.delivery", "line_id", string="Deliveries", copy=False)
    quantity_unplanned = fields.Float(string="Not planned yet", digits=(16, 2),
                                      compute="_compute_quantity_unplanned")  # fmt: skip

    _quantity_positive = models.Constraint("quantity >= 0", "The quantity cannot be negative.")

    @api.depends("quantity", "price")
    def _compute_subtotal(self) -> None:
        for line in self:
            line.subtotal = (line.quantity or 0.0) * (line.price or 0.0)

    @api.depends("quantity", "delivery_ids.quantity")
    def _compute_quantity_unplanned(self) -> None:
        for line in self:
            line.quantity_unplanned = line.quantity - sum(line.delivery_ids.mapped("quantity"))

    @view(id="order_line_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("product"), ui.field("quantity"), ui.custom_fields()),
                    ui.group(ui.field("price"), ui.field("subtotal")),
                ),
                ui.notebook(
                    ui.page("Deliveries",
                        ui.group(ui.field("quantity_unplanned")),
                        ui.field("delivery_ids",
                            ui.list(ui.field("date"), ui.field("quantity"), ui.field("note"),
                                    editable="bottom"),
                            nolabel=True),
                        name="deliveries", invisible="not parent.customer_id"),
                    ui.page("Notes", ui.field("note", nolabel=True), name="notes"),
                ),
            ),
            string="Order line",
            parent="shop.order",  # for conditions on the order it is edited in
        )  # fmt: skip
