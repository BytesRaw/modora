# SPDX-License-Identifier: Apache-2.0
"""Quotations, and the orders they become (ARCHITECTURE §5.10).

One record goes from ``draft`` to ``sent`` and ``confirmed``. What a customer has in hand does
not change under them: the content of an order that is not a draft is refused, whoever writes,
and *Change* (:meth:`SalesOrder.action_revise`) keeps the version there was before it makes the
order a draft again.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import timedelta
from typing import Any

from modora import _, report, ui, view
from modora.exceptions import UserError
from modora.orm import Command, api, fields, models
from modora.tools import amounts
from modora.tools.formatting import format_amount

from .order_line import COSTS, SEEN_BY

STATES = [("draft", "Quotation"), ("sent", "Sent"), ("confirmed", "Order"),
          ("declined", "Declined"), ("cancelled", "Cancelled")]  # fmt: skip
PROGRESS = [("nothing", "Nothing"), ("part", "In part"), ("all", "All")]
OPEN = ("draft", "sent")
LOCKED = {
    "contact_id", "date", "company_id", "currency_id", "pricelist_id", "intro", "terms",
    "billing_address_id", "delivery_address_id", "template_id",
}  # fmt: skip
"""What a customer has in hand, besides the lines: changed in a new version only."""
BY_BUTTONS = {"state", "version", "date_confirmed"}
"""What only the actions of an order write."""


def _valid_until(model: Any) -> Any:
    days = model.env.company.sales_valid_days
    return fields.Date.today(model) + timedelta(days=days) if days else False


class SalesOrder(models.Model):
    _name = "sales.order"
    _inherit = ["catalog.document.mixin", "mail.link.mixin", "mail.thread"]  # noqa: RUF012
    _description = "Order"
    _order = "date desc, id desc"
    _search_fields = ("name", "customer_reference")
    _custom_fields = True

    name = fields.Char(string="Number", required=True, default="New", index=True, copy=False)
    state = fields.Selection(STATES, string="Status", default="draft", required=True, index=True,
                             copy=False, tracking=True)  # fmt: skip
    contact_id = fields.Many2one(required=True, tracking=True)
    date = fields.Date(copy=False)
    user_id = fields.Many2one("auth.user", string="Salesperson", index=True, tracking=True,
                              default=lambda self: self.env.uid, ondelete="set null")  # fmt: skip
    team_id = fields.Many2one(
        "org.team", string="Team", index=True, ondelete="set null", tracking=True,
        default=lambda self: self.env["org.team"]._teams_of([self.env.uid]).get(self.env.uid, False),
    )  # fmt: skip
    valid_until = fields.Date(default=_valid_until, copy=False, tracking=True,
                              help="The customer can sign until the end of this day.")  # fmt: skip
    is_expired = fields.Boolean(string="Expired", compute="_compute_is_expired",
                                search="_search_is_expired")  # fmt: skip
    version = fields.Integer(default=1, readonly=True, copy=False)
    version_ids = fields.One2many("sales.order.version", "order_id", string="Earlier versions",
                                  readonly=True)  # fmt: skip
    customer_reference = fields.Char(string="Customer's reference", copy=False,
                                     help="The number of their own order.")  # fmt: skip
    billing_address_id = fields.Many2one("contact.address", string="Invoice address",
                                         ondelete="restrict",
                                         domain="[('contact_id', '=', contact_id)]")  # fmt: skip
    delivery_address_id = fields.Many2one("contact.address", string="Delivery address",
                                          ondelete="restrict",
                                          domain="[('contact_id', '=', contact_id)]",
                                          help="Its country decides the taxes.")  # fmt: skip
    template_id = fields.Many2one("sales.template", string="Template", ondelete="set null")
    intro = fields.Text(string="Introduction", help="Printed above the lines.")
    terms = fields.Text(default=lambda self: self.env.company.sales_terms)
    line_ids = fields.One2many("sales.order.line", "order_id", string="Lines", copy=True)
    sold_ids = fields.One2many("sales.order.line", "order_id", string="Delivered and invoiced",
                               domain=[("sold", "=", True)], copy=False)  # fmt: skip
    date_confirmed = fields.Date(string="Ordered on", readonly=True, copy=False, index=True)
    decline_reason = fields.Text(string="Why declined", copy=False)
    delivery_state = fields.Selection(PROGRESS, string="Delivered", store=True,
                                      compute="_compute_progress")  # fmt: skip
    invoice_state = fields.Selection(PROGRESS, string="Invoiced", store=True,
                                     compute="_compute_progress")  # fmt: skip
    margin = fields.Monetary(compute="_compute_margin", store=True, groups=COSTS)
    can_make_template = fields.Boolean(compute="_compute_can_make_template")
    margin_rate = fields.Float(string="Margin (%)", compute="_compute_margin_rate",
                               digits=(6, 1), groups=COSTS)  # fmt: skip

    company_currency_id = fields.Many2one(related="company_id.currency_id",
                                          string="Company currency")  # fmt: skip
    revenue = fields.Monetary(compute="_compute_revenue", store=True,
                              currency_field="company_currency_id",
                              help="Without taxes, in the company's currency at the rate of the "
                                   "day.")  # fmt: skip
    company_margin = fields.Monetary(string="Margin in company currency", store=True,
                                     compute="_compute_revenue", groups=COSTS,
                                     currency_field="company_currency_id")  # fmt: skip

    # the overview's sums of a period are read from this index alone
    _sold_idx = models.Index("date_confirmed", *SEEN_BY, "contact_id", "revenue",
                             "company_margin", where="state = 'confirmed'")  # fmt: skip
    _date_id_idx = models.Index("date", "id")  # the list order: read, never sorted
    _seen_idx = models.Index("company_id", "user_id", "team_id", "state")

    # ------------------------------------------------------------ computes
    def _compute_display_name(self) -> None:
        for order in self:
            order.display_name = order.name or ""

    @api.depends("valid_until", "state")
    def _compute_is_expired(self) -> None:
        today = fields.Date.today(self)
        for order in self:
            until = order.valid_until
            order.is_expired = bool(order.state in OPEN and until and until < today)

    def _search_is_expired(self, operator: str, value: Any) -> list[Any]:
        if operator not in ("=", "!="):
            raise ValueError(f"is_expired: operator {operator!r} is not supported")
        today = fields.Date.today(self)
        if bool(value) == (operator == "="):
            return [("state", "in", list(OPEN)), ("valid_until", "<", today)]
        return ["|", "|", ("state", "not in", list(OPEN)), ("valid_until", "=", False),
                ("valid_until", ">=", today)]  # fmt: skip

    @api.depends("line_ids.quantity", "line_ids.quantity_delivered", "line_ids.quantity_invoiced",
                 "line_ids.counts")  # fmt: skip
    def _compute_progress(self) -> None:
        for order in self:
            lines = order.line_ids.filtered("counts")
            order.delivery_state = _progress(lines, "quantity_delivered")
            order.invoice_state = _progress(lines, "quantity_invoiced")

    @api.depends("line_ids.margin", "line_ids.counts")
    def _compute_margin(self) -> None:
        for order in self:
            order.margin = amounts.add(order.line_ids.filtered("counts").sudo().mapped("margin"))

    @api.depends("line_ids.revenue", "line_ids.company_margin", "line_ids.counts")
    def _compute_revenue(self) -> None:
        for order in self:
            counted = order.line_ids.filtered("counts").sudo()
            order.revenue = amounts.add(counted.mapped("revenue"))
            order.company_margin = amounts.add(counted.mapped("company_margin"))

    @api.depends("margin", "untaxed")
    def _compute_margin_rate(self) -> None:
        for order in self:
            order.margin_rate = (
                100 * (order.margin or 0.0) / order.untaxed if order.untaxed else 0.0
            )

    def _compute_can_make_template(self) -> None:
        allowed = self.env["sales.template"]._access_info("create")[0]
        for order in self:
            order.can_make_template = allowed

    # ------------------------------------------------------------ writing
    @api.private
    def _by_server(self) -> bool:
        """Only code of the server changes what is locked, with ``sales_open=True`` in the
        context as superuser: a client sends a context too."""
        return self.env.su and bool(self.env.context.get("sales_open"))

    @api.private
    def _open(self) -> Any:
        """These orders for code that changes what is locked: a button, the customer's link."""
        return self.sudo().with_context(sales_open=True)

    @api.private
    def _check_open(self) -> None:
        if self._by_server():
            return
        closed = self.filtered(lambda order: order.state != "draft")
        if closed:
            raise UserError(_("{order} is not a draft any more. Use “Change” to make a new "
                              "version of it.", order=closed[0].name))  # fmt: skip

    def create(self, vals_list: Any) -> Any:
        rows = [dict(vals) for vals in vals_list]
        unnamed = [vals for vals in rows if not vals.get("name") or vals["name"] == "New"]
        if unnamed:  # one sequence update for the whole batch
            numbers = self.env["sys.sequence"].sudo().next_many_by_code("sales.order", len(unnamed))
            for vals, number in zip(unnamed, numbers, strict=True):
                vals["name"] = number
        # orders from elsewhere come in the state they had, once their lines are there
        states = [(vals.pop("state", None) or "draft", vals.get("date_confirmed")) for vals in rows]
        orders = super().create(rows)
        for order, vals in zip(orders, rows, strict=True):
            if vals.get("template_id") and not vals.get("line_ids"):
                order._use_template(given=vals.keys())
        groups: dict[Any, list[int]] = {}
        for order, (state, day) in zip(orders, states, strict=True):
            if state != "draft":
                day = (day or order.date) if state == "confirmed" else day
                groups.setdefault((state, day), []).append(order.id)
        for (state, day), ids in groups.items():
            self.browse(ids)._put({"state": state, "date_confirmed": day or False})
        return orders

    def write(self, vals: Any) -> bool:
        vals = dict(vals)
        if not self._by_server():
            for name in BY_BUTTONS & vals.keys():
                if all(order[name] == vals[name] for order in self):
                    del vals[name]
                else:
                    raise UserError(_("The status, the version and the day of an order follow "
                                      "from its buttons."))  # fmt: skip
            if not LOCKED.isdisjoint(vals):
                self._check_open()
        result = super().write(vals)
        if vals.get("template_id"):
            for order in self.filtered(lambda order: not order.line_ids):
                order._use_template(given=vals.keys())
        return result

    @api.private
    def _put(self, vals: dict[str, Any]) -> None:
        """Write what only the actions of an order write."""
        self._open().write(vals)

    def unlink(self) -> bool:
        kept = self.filtered(lambda order: order.state not in ("draft", "cancelled"))
        if kept:
            raise UserError(_("Cancel {order} before you delete it.", order=kept[0].name))
        return super().unlink()

    @api.constrains("state", "line_ids")
    def _check_lines(self) -> None:
        for order in self:
            if order.state in ("sent", "confirmed") and not order.line_ids.filtered("counts"):
                raise UserError(_("{order} has no products.", order=order.name))

    @api.private
    def _tax_country(self) -> Any:
        return self.delivery_address_id.sudo().country_id or None

    @api.onchange("delivery_address_id")
    def _onchange_delivery_address(self) -> None:
        self._fill_lines(self.line_ids)

    @api.onchange("contact_id")
    def _onchange_contact(self) -> None:
        for name in ("billing_address_id", "delivery_address_id"):
            if self[name] and self[name].contact_id != self.contact_id:
                self[name] = self[name].browse()
        super()._onchange_contact()  # type: ignore[misc]

    @api.onchange("user_id")
    def _onchange_user(self) -> None:
        """A salesperson sells for their team."""
        teams = self.env["org.team"]._teams_of([self.user_id.id] if self.user_id else [])
        self.team_id = teams.get(self.user_id.id) or self.team_id

    # ------------------------------------------------------------ templates
    @api.onchange("template_id")
    def _onchange_template(self) -> None:
        self._take_texts(self.template_id)

    @api.private
    def _take_texts(self, template: Any, given: Iterable[str] = ()) -> None:
        for name in {"intro", "terms"} - set(given):
            if template[name]:
                self[name] = template[name]
        if template.valid_days and "valid_until" not in given:
            self.valid_until = fields.Date.today(self) + timedelta(days=template.valid_days)

    @api.private
    def _use_template(self, given: Iterable[str] = ()) -> None:
        """Take the lines of the template, and its texts where none were ``given``."""
        self.ensure_one()
        self._take_texts(self.template_id, given)
        self.env["sales.order.line"].create(
            [{**vals, "order_id": self.id} for vals in self.template_id._lines()]
        )

    def action_use_template(self) -> bool:
        """Add the lines of the template after those there are."""
        self.check_access("write")
        for order in self.filtered("template_id"):
            last = max(order.line_ids.mapped("sequence"), default=0)
            self.env["sales.order.line"].create([
                {**vals, "order_id": order.id, "sequence": last + vals["sequence"]}
                for vals in order.template_id._lines()
            ])  # fmt: skip
        return True

    def action_save_template(self) -> dict[str, Any]:
        """Make a template of this order, and open it."""
        self.ensure_one()
        template = self.env["sales.template"].create({
            "name": _("Like {order}", order=self.name), "intro": self.intro, "terms": self.terms,
            "line_ids": [Command.create({
                "sequence": line.sequence, "kind": line.kind, "product_id": line.product_id.id,
                "description": line.description, "quantity": line.quantity,
                "unit_id": line.unit_id.id, "optional": line.optional,
            }) for line in self.line_ids],
        })  # fmt: skip
        action = self.env["sys.action"].load_action("sales.action_templates")
        return {**action, "views": ["form"], "res_id": template.id}

    # ------------------------------------------------------------ the way of an order
    @api.private
    def _enter(
        self, state: str, sources: Iterable[str], values: dict[str, Any] | None = None
    ) -> None:
        """Take the orders from one of ``sources`` to ``state``, for who may write them."""
        self.check_access("write")
        wrong = self.filtered(lambda order: order.state not in sources)
        if wrong:
            labels = dict(self._fields["state"]._description_selection(self.env))  # type: ignore[attr-defined]
            raise UserError(_("{order}: this cannot be done now, its status is “{state}”.",
                              order=wrong[0].name, state=labels[wrong[0].state]))  # fmt: skip
        self._put({"state": state, **(values or {})})

    @api.tool(confirm=True)
    @api.batch_action("Confirm", icon="check", sequence=1)
    def action_confirm(self) -> bool:
        """The customer has said yes: quotations become orders."""
        self._enter("confirmed", ("draft", "sent", "declined"), {
            "date_confirmed": fields.Date.today(self), "decline_reason": False,
        })  # fmt: skip
        self._subscribe({order.id: order.contact_id.ids for order in self})
        self._confirmed(self.env.user.name)
        return True

    @api.private
    def _confirmed(self, who: str) -> None:
        """``who`` (a colleague, or a customer who signed) has just confirmed these orders: the
        place for what other modules do then. Orders brought in as confirmed do not pass here."""

    @api.tool(confirm=True)
    @api.batch_action("Mark as sent", icon="mail", sequence=2)
    def action_mark_sent(self) -> bool:
        """The customer has the quotation, by another way than this app."""
        self._enter("sent", ("draft",))
        return True

    @api.tool(confirm=True)
    def action_decline(self, reason: str = "") -> bool:
        """The customer has said no."""
        self._enter("declined", OPEN, {"decline_reason": reason or False})
        return True

    @api.tool(confirm=True)
    @api.batch_action("Cancel orders", icon="close", confirm="Cancel these orders?", sequence=8)
    def action_cancel(self) -> bool:
        """Cancel quotations and orders nothing was delivered or invoiced of."""
        self._check_nothing_done()
        self._enter("cancelled", ("draft", "sent", "confirmed", "declined"))
        return True

    @api.private
    def _check_nothing_done(self) -> None:
        for order in self:
            if {order.delivery_state, order.invoice_state} != {"nothing"}:
                raise UserError(_("Something of {order} is delivered or invoiced already.",
                                  order=order.name))  # fmt: skip

    def action_revise(self) -> bool:
        """Change what was sent or ordered: keep it as a version, and start the next one."""
        self.check_access("write")
        for order in self.filtered(lambda order: order.state != "draft"):
            if order.state != "cancelled":
                self.env["sales.order.version"]._keep(order)
            order._put({
                "state": "draft", "date_confirmed": False, "decline_reason": False,
                "version": order.version + (order.state != "cancelled"),
                # a quotation that is sent again has to be valid again
                **({"valid_until": _valid_until(order.with_company(order.company_id))}
                   if order.valid_until and order.valid_until < fields.Date.today(self) else {}),
            })  # fmt: skip
        return True

    @api.tool(confirm=True)
    @api.batch_action("Mark as delivered", icon="box", sequence=3)
    def action_deliver(self) -> bool:
        """Everything of these orders is delivered."""
        return self._finish("quantity_delivered")

    @api.tool(confirm=True)
    @api.batch_action("Mark as invoiced", icon="file", sequence=4)
    def action_invoice(self) -> bool:
        """Everything of these orders is invoiced."""
        return self._finish("quantity_invoiced")

    @api.private
    def _finish(self, name: str) -> bool:
        self.check_access("write")
        if any(order.state != "confirmed" for order in self):
            raise UserError(_("Only confirmed orders are delivered and invoiced."))
        lines = self.mapped("line_ids").filtered("counts")
        lines._write_each([{name: line.quantity} for line in lines])
        return True

    @api.private
    def _message_contacts(self) -> dict[int, list[int]]:
        return {order.id: [order.contact_id.id] for order in self if order.contact_id}

    # ------------------------------------------------------------ report
    @api.batch_action("Print", icon="print", access="read", sequence=6)
    @api.readonly
    def action_print(self) -> dict[str, Any]:
        """The client action printing the orders."""
        return {"type": "report", "report": "sales.report_order", "res_ids": self.ids}

    @api.private
    def _title(self) -> str:
        """What the document is called: its kind, number and version."""
        kind = _("Order {name}", name=self.name) if self.state == "confirmed" else _(
            "Quotation {name}", name=self.name)  # fmt: skip
        return (
            f"{kind} ({_('version {number}', number=self.version)})" if self.version > 1 else kind
        )

    @api.private
    def _printed(self) -> tuple[Any, Any]:
        """The lines of the offer, and the optional items nobody has taken yet."""
        extra = self.line_ids.filtered(lambda line: line.optional and not line.chosen)
        return self.line_ids - extra, extra

    @api.private
    def _money(self, amount: float) -> str:
        """An amount of this order as text, in the language of the context."""
        return format_amount(amount, self.currency_id.sudo(), self.env.lang)

    @api.private
    def _span(self, line: Any) -> Any:
        """A section with what its lines come to, or a note, across the table."""
        if line.kind == "product":
            return None
        total = ""
        if line.kind == "section":
            total = self._money(self._section_total(line))
        return report.span(line.description or "", total, bold=line.kind == "section")

    @api.private
    def _section_total(self, section: Any) -> float:
        """What the lines between ``section`` and the next one come to, without taxes."""
        found, inside = [], False
        for line in self.line_ids:
            if line.kind == "section":
                inside = line == section
            elif inside and line.counts:
                found.append(line.untaxed)
        return amounts.add(found)

    @report(id="report_order", name="Quotation or order",
            filename=lambda orders: f"{orders.name}.pdf")  # fmt: skip
    def report_order(self) -> Any:
        return report.document(
            report.for_each(
                self, lambda order: report.page(*order._page(), company=order.company_id)
            )
        )

    @api.private
    def _page(self) -> list[Any]:
        """The parts of the printed order. Modules add theirs."""
        lines, extra = self._printed()
        cols = ["label", "quantity", "unit_id", "price"]
        if any(line.discount for line in self.line_ids):
            cols.append("discount")
        cols.append("untaxed")
        facts = ["date", "valid_until" if self.state != "confirmed" else "date_confirmed", "user_id",
                 "customer_reference"]  # fmt: skip
        delivery = self.delivery_address_id
        headers = [_("Description"), _("Quantity"), _("Unit"), _("Price"),
                   *([_("Discount (%)")] if "discount" in cols else []), _("Amount")]  # fmt: skip
        return [
            report.columns(
                report.block(
                    report.address(self.contact_id),
                    *([report.spacer(2), report.text(_("Delivery to"), muted=True),
                       report.address(delivery)] if delivery else []),
                ),
                report.fields(self, [name for name in facts if self[name]]),
            ),
            report.spacer(4),
            report.title(self._title()),
            report.text(self.intro) if self.intro else None,
            report.table(lines, cols, headers, self._span),
            report.totals(self, ["untaxed", "tax_amount", "total"]),
            report.text(self.tax_summary, size=8, muted=True, align="right")
            if self.tax_summary else None,
            *([report.heading(_("Optional items"), 3), report.table(extra, cols, headers)]
              if extra else []),
            *([report.spacer(4), report.text(self.terms)] if self.terms else []),
        ]  # fmt: skip

    # ------------------------------------------------------------ views
    @view(id="order_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("name"), ui.field("date"), ui.field("contact_id"),
            ui.field("customer_reference", optional="hide"),
            ui.field("user_id", widget="many2one_avatar"), ui.field("team_id", optional="hide"),
            ui.field("valid_until", optional="hide"), ui.field("date_confirmed", optional="hide"),
            ui.field("untaxed", sum="Without taxes", optional="hide"),
            ui.field("total", sum="Total"),
            ui.field("margin", sum="Margin", optional="hide"),
            ui.field("state", widget="badge"), ui.field("is_expired", optional="hide"),
            ui.field("delivery_state", optional="hide"), ui.field("invoice_state", optional="hide"),
            ui.field("activity_date", optional="hide"), ui.custom_fields(),
        )  # fmt: skip

    @view(id="order_kanban", type="kanban")
    def _view_kanban(self) -> Any:
        return ui.kanban(
            ui.div(ui.field("name"), class_="md-card-title"),
            ui.field("contact_id"),
            ui.div(ui.field("total"), ui.field("date"), class_="md-card-meta"),
            ui.div(ui.field("is_expired", widget="badge", options={"tone": "amber"},
                            invisible="not is_expired"),
                   class_="md-card-tags", invisible="not is_expired"),
            ui.div(ui.field("activity_summary"), ui.field("activity_state", widget="badge"),
                   invisible="not activity_state", class_="md-card-meta"),
            ui.field("user_id", widget="many2one_avatar"),
            default_group_by="state", sum="total", quick_create=False,
        )  # fmt: skip

    @view(id="order_form", type="form")
    def _view_form(self) -> Any:
        closed = "state != 'draft'"
        return ui.form(
            ui.header(
                ui.button("action_send", string="Send",
                          invisible="state not in ('draft', 'sent', 'confirmed') or not id"),
                ui.button("action_confirm", string="Confirm", class_="md-primary",
                          invisible="state not in ('draft', 'sent', 'declined') or not id"),
                ui.button("action_mark_sent", string="Mark as sent",
                          invisible="state != 'draft' or not id"),
                ui.button("action_open_online", string="Customer's page",
                          invisible="state not in ('sent', 'confirmed', 'declined')"),
                ui.button("action_revise", string="Change", invisible="state == 'draft'",
                          confirm="Make a new version? The one there is stays under "
                                  "“Versions”."),
                ui.button("action_decline", string="Declined", invisible="state != 'sent'"),
                ui.button("action_cancel", string="Cancel", confirm="Cancel this order?",
                          invisible="state == 'cancelled' or not id"),
                ui.field("state", widget="statusbar",
                         options={"visible": ["draft", "sent", "confirmed"]}),
            ),
            ui.sheet(
                ui.field("can_make_template", invisible=True),
                ui.stat_buttons(
                    ui.stat_button("sales.action_order_links", type="action",
                                   string="Private links", icon="link",
                                   count="link_count", invisible="not link_count"),
                ),
                ui.group(
                    ui.group(
                        ui.field("contact_id", widget="many2one_avatar",
                                 options={"image": "image"}, readonly=closed),
                        ui.field("template_id", readonly=closed,
                                 help="Its lines come in when the quotation is saved.",
                                 invisible="state != 'draft'"),
                        ui.button("action_use_template", string="Add the lines of the template",
                                  invisible="not template_id or state != 'draft' or not id"),
                        ui.field("customer_reference"),
                        ui.field("decline_reason", invisible="state != 'declined'"),
                        ui.custom_fields(),
                        name="main",
                    ),
                    ui.group(
                        ui.field("date", readonly=closed),
                        ui.field("valid_until"),
                        ui.field("is_expired", widget="badge", options={"tone": "amber"},
                                 invisible="not is_expired"),
                        ui.field("date_confirmed", invisible="not date_confirmed"),
                        ui.field("pricelist_id", readonly=closed),
                        ui.field("currency_id", readonly=closed),
                        ui.field("version", invisible="version < 2"),
                        ui.field("is_signed", invisible="not is_signed"),
                        name="terms",
                    ),
                ),
                ui.notebook(
                    ui.page("Lines",
                        ui.field("line_ids",
                            ui.list(
                                ui.field("sequence", widget="handle"),
                                ui.field("kind", column_invisible=True),
                                ui.field("product_id", domain="[('can_sell', '=', True)]"),
                                ui.field("option_ids", widget="many2many_tags", optional="hide",
                                         domain="[('id', 'in', allowed_option_ids)]"),
                                ui.field("allowed_option_ids", column_invisible=True),
                                ui.field("description"),
                                ui.field("quantity"), ui.field("unit_id", optional="hide"),
                                ui.field("price"),
                                ui.field("price_manual", column_invisible=True),
                                ui.field("discount", optional="hide"),
                                ui.field("tax_ids", widget="many2many_tags", optional="hide"),
                                ui.field("optional", optional="show"),
                                ui.field("margin", optional="hide"),
                                ui.field("untaxed"), ui.custom_fields(),
                                editable="bottom",
                                text_rows={"by": "kind", "text": "description",
                                           "headings": ["section"], "notes": ["note"]},
                            ),
                            readonly=closed, nolabel=True),
                        ui.group(
                            ui.group(ui.field("tax_summary", invisible="not tax_summary"),
                                     ui.field("margin", invisible="not margin"),
                                     ui.field("margin_rate", invisible="not margin"),
                                     name="insight"),
                            ui.group(ui.field("untaxed"), ui.field("tax_amount"),
                                     ui.field("total"), name="totals"),
                        ),
                        name="lines"),
                    ui.page("Delivered and invoiced",
                        ui.group(
                            ui.group(ui.field("delivery_state"),
                                     ui.button("action_deliver", string="All is delivered",
                                               invisible="delivery_state == 'all'"),
                                     name="delivery"),
                            ui.group(ui.field("invoice_state"),
                                     ui.button("action_invoice", string="All is invoiced",
                                               invisible="invoice_state == 'all'"),
                                     name="invoicing"),
                        ),
                        ui.field("sold_ids", ui.list(
                            ui.field("label", readonly=True), ui.field("quantity", readonly=True),
                            ui.field("unit_id", readonly=True), ui.field("quantity_delivered"),
                            ui.field("quantity_invoiced"),
                            editable="bottom", create=False, delete=False,
                        ), nolabel=True),
                        name="progress", invisible="state != 'confirmed'"),
                    ui.page("Texts",
                        ui.group(ui.field("intro", readonly=closed),
                                 ui.field("terms", readonly=closed), name="texts"),
                        name="texts"),
                    ui.page("Other", ui.group(
                        ui.group(ui.field("user_id", widget="many2one_avatar"),
                                 ui.field("team_id"),
                                 ui.field("company_id", readonly=closed), name="ours"),
                        ui.group(ui.field("billing_address_id", readonly=closed,
                                          context="{'default_contact_id': contact_id, 'default_type': 'invoice'}"),
                                 ui.field("delivery_address_id", readonly=closed,
                                          context="{'default_contact_id': contact_id, 'default_type': 'delivery'}"),
                                 name="addresses"),
                        ui.button("action_save_template", string="Save as template",
                                  invisible="not id or not can_make_template"),
                    ), name="other"),
                    ui.page("Versions",
                        ui.field("version_ids", nolabel=True, readonly=True),
                        name="versions", invisible="not version_ids"),
                    ui.page("Signatures",
                        ui.field("signature_ids", nolabel=True, readonly=True),
                        name="signatures", invisible="not signature_ids"),
                ),
            ),
            ui.chatter(),
        )  # fmt: skip

    @view(id="order_activity", type="activity")
    def _view_activity(self) -> Any:
        return ui.activity(ui.field("contact_id"), ui.field("total"))

    @view(id="order_calendar", type="calendar")
    def _view_calendar(self) -> Any:
        return ui.calendar(
            ui.field("contact_id"), ui.field("total"), ui.field("state", widget="badge", filter=True),
            date_start="date", color="state", quick_create=False,
        )  # fmt: skip

    @view(id="order_pivot", type="pivot")
    def _view_pivot(self) -> Any:
        return ui.pivot(ui.field("user_id"), ui.field("state", role="column"),
                        ui.field("untaxed", role="measure"))  # fmt: skip

    @view(id="order_graph", type="graph")
    def _view_graph(self) -> Any:
        return ui.graph(ui.field("date", interval="month"), ui.field("state"),
                        ui.field("untaxed", role="measure"))  # fmt: skip

    @view(id="sales_dashboard", type="dashboard")
    def _view_dashboard(self) -> Any:
        ordered = {"domain": [("state", "=", "confirmed")], "date": "date_confirmed"}
        year = {**ordered, "last": "12 months", "width": 2}
        return ui.dashboard(
            ui.kpi("Sold this month", name="sold", measure="revenue",
                   action="sales.action_orders", **ordered),
            ui.kpi("Margin this month", name="margin", measure="company_margin",
                   action="sales.action_orders", **ordered),
            ui.kpi("Orders this month", name="orders", action="sales.action_orders", **ordered),
            ui.kpi("Open quotations", name="quotations", domain=[("state", "in", list(OPEN))],
                   action="sales.action_quotations"),
            ui.tile("Sold by month",
                    ui.graph(ui.field("date_confirmed"), ui.field("revenue", role="measure")),
                    name="by_month", **year),
            ui.tile("Sales and targets",
                    ui.graph(ui.field("date"), ui.field("revenue", role="measure"),
                             ui.field("target", role="measure")),
                    model="sales.performance", date="date", last="6 months", width=2,
                    name="targets"),
            ui.tile("Products",
                    ui.pivot(ui.field("product_id"), ui.field("revenue", role="measure"),
                             ui.field("quantity", role="measure"), default_order="revenue desc",
                             limit=6),
                    model="sales.order.line", domain=[("sold", "=", True)], date="date",
                    last="12 months", width=2, name="products"),
            ui.tile("Customers",
                    ui.pivot(ui.field("contact_id"), ui.field("revenue", role="measure"),
                             default_order="revenue desc", limit=6),
                    name="customers", **year),
            ui.tile("Salespeople",
                    ui.pivot(ui.field("user_id"), ui.field("revenue", role="measure"),
                             default_order="revenue desc", limit=6),
                    name="people", **year),
            ui.tile("Quotations that wait",
                    ui.list(ui.field("name"), ui.field("contact_id"), ui.field("total"),
                            ui.field("valid_until"), limit=5, default_order="valid_until, id"),
                    domain=[("state", "=", "sent")], width=2, name="waiting"),
        )  # fmt: skip

    @view(id="order_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name", filter_domain="['|', '|', ('name', 'ilike', self), "
                                           "('customer_reference', 'ilike', self), "
                                           "('contact_id.name', 'ilike', self)]"),
            ui.field("contact_id"), ui.field("user_id"), ui.field("team_id"), ui.field("date"),
            ui.field("line_ids", string="Product",
                     filter_domain="[('line_ids.product_id.name', 'ilike', self)]"),
            ui.custom_fields(),
            ui.filter("mine", "Mine", domain="[('user_id', '=', uid)]"),
            ui.filter("my_team", "My team",
                      domain="['|', ('team_id.member_ids.user_id', '=', uid), "
                             "('team_id.leader_id', '=', uid)]"),
            ui.separator(),
            ui.filter("quotations", "Quotations", domain=[("state", "in", ["draft", "sent"])]),
            ui.filter("orders", "Orders", domain=[("state", "=", "confirmed")]),
            ui.filter("expired", "Expired", domain=[("is_expired", "=", True)]),
            ui.filter("declined", "Declined", domain=[("state", "=", "declined")]),
            ui.separator(),
            ui.filter("to_deliver", "To deliver",
                      domain=[("state", "=", "confirmed"), ("delivery_state", "!=", "all")]),
            ui.filter("to_invoice", "To invoice",
                      domain=[("state", "=", "confirmed"), ("invoice_state", "!=", "all")]),
            ui.separator(),
            ui.filter("late", "Late activities", domain=[("activity_state", "=", "overdue")]),
            ui.group_by("state"), ui.group_by("contact_id"), ui.group_by("user_id"),
            ui.group_by("team_id"), ui.group_by("date"),
        )  # fmt: skip


def _progress(lines: Any, name: str) -> str:
    """How much of ``lines`` is done, by the quantities in field ``name``."""
    todo = [line for line in lines if (line.quantity or 0.0) > 0]
    if not any(line[name] for line in todo):
        return "nothing"
    return "all" if all((line[name] or 0.0) >= line.quantity for line in todo) else "part"
