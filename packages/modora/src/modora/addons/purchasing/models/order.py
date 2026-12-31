# SPDX-License-Identifier: Apache-2.0
"""What one supplier is asked, answers and is ordered from: one record (ARCHITECTURE §5.13).

It goes from ``draft`` to ``asked``, ``answered`` and ``ordered``. What a supplier has an order
for does not change under them: *Change* keeps the printed order on the record and opens it
again as its next version.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from modora import _, report, ui, view
from modora.addons.catalog.models.document import progress
from modora.exceptions import UserError
from modora.orm import api, fields, models
from modora.tools import amounts

from .order_line import SEEN_BY

STATES = [("draft", "Draft"), ("asked", "Asked"), ("answered", "Answered"),
          ("ordered", "Ordered"), ("unchosen", "Not chosen"), ("cancelled", "Cancelled")]  # fmt: skip
PROGRESS = [("nothing", "Nothing"), ("part", "In part"), ("all", "All")]
OPEN = ("draft", "asked", "answered")
LOCKED = {"contact_id", "date", "company_id", "currency_id", "intro", "terms"}
"""What a supplier has in hand, besides the lines: changed in a new version only."""
BY_BUTTONS = {"state", "version", "date_ordered", "request_id"}
"""What only the actions of an order write."""
FINE = Decimal(1).scaleb(-6)


def _answer_until(model: Any) -> Any:
    days = model.env.company.purchasing_answer_days
    return fields.Date.today(model) + timedelta(days=days) if days else False


class PurchasingOrder(models.Model):
    _name = "purchasing.order"
    _inherit = [  # noqa: RUF012
        "catalog.document.mixin", "approval.mixin", "mail.link.mixin", "mail.thread",
    ]  # fmt: skip
    _description = "Purchase order"
    _order = "date desc, id desc"
    _search_fields = ("name", "supplier_reference")
    _custom_fields = True
    _tax_use = "purchase"
    _approval_actions = frozenset({"action_order"})

    name = fields.Char(string="Number", required=True, default="New", index=True, copy=False)
    state = fields.Selection(STATES, string="Status", default="draft", required=True, index=True,
                             copy=False, tracking=True)  # fmt: skip
    contact_id = fields.Many2one(string="Supplier", required=True, tracking=True)
    date = fields.Date(copy=False)
    user_id = fields.Many2one("auth.user", string="Buyer", index=True, tracking=True,
                              default=lambda self: self.env.uid, ondelete="set null")  # fmt: skip
    team_id = fields.Many2one(
        "org.team", string="Team", index=True, ondelete="set null", tracking=True,
        default=lambda self: self.env["org.team"]._teams_of([self.env.uid]).get(self.env.uid, False),
    )  # fmt: skip
    request_id = fields.Many2one("purchasing.request", string="Request", index=True, readonly=True,
                                 copy=False, ondelete="set null")  # fmt: skip
    answer_until = fields.Date(string="Answer by", default=_answer_until, copy=False)
    expected_date = fields.Date(string="Comes on", copy=False, tracking=True,
                                help="The day the supplier names, for all of it. Without one, "
                                     "each line counts its days from the day of the order.")  # fmt: skip
    supplier_reference = fields.Char(string="Supplier's reference", copy=False, tracking=True,
                                     help="The number of their offer or order.")  # fmt: skip
    intro = fields.Text(string="Introduction", help="Printed above the lines.")
    terms = fields.Text(default=lambda self: self.env.company.purchasing_terms)
    version = fields.Integer(default=1, readonly=True, copy=False)
    date_ordered = fields.Date(string="Ordered on", readonly=True, copy=False, index=True)
    line_ids = fields.One2many("purchasing.order.line", "order_id", string="Lines", copy=True)
    ordered_ids = fields.One2many("purchasing.order.line", "order_id", string="Received and billed",
                                  domain=[("ordered", "=", True)], copy=False)  # fmt: skip
    receipt_state = fields.Selection(PROGRESS, string="Received", store=True,
                                     compute="_compute_progress")  # fmt: skip
    bill_state = fields.Selection(PROGRESS, string="Billed", store=True,
                                  compute="_compute_progress")  # fmt: skip
    due_date = fields.Date(string="Next delivery", compute="_compute_due_date", store=True,
                           help="When the first of what is still to come is expected.")  # fmt: skip
    is_late = fields.Boolean(string="Late", compute="_compute_is_late", search="_search_is_late")
    company_currency_id = fields.Many2one(related="company_id.currency_id",
                                          string="Company currency")  # fmt: skip
    spent = fields.Monetary(compute="_compute_spent", store=True,
                            currency_field="company_currency_id",
                            help="Without taxes, in the company's currency at the rate of the "
                                 "day.")  # fmt: skip

    # the overview's sums of a period, and what is late, are read from these alone
    _spent_idx = models.Index("date_ordered", *SEEN_BY, "contact_id", "spent",
                              where="state = 'ordered'")  # fmt: skip
    _due_idx = models.Index("due_date", *SEEN_BY, where="due_date IS NOT NULL")
    _date_id_idx = models.Index("date", "id")  # the list order: read, never sorted
    _seen_idx = models.Index("company_id", "user_id", "team_id", "state")

    @api.private
    def _rate_date(self) -> Any:
        return self.date_ordered or self.date

    # ------------------------------------------------------------ computes
    def _compute_display_name(self) -> None:
        for order in self:
            order.display_name = order.name or ""

    @api.depends("line_ids.quantity", "line_ids.quantity_received", "line_ids.quantity_billed",
                 "line_ids.counts")  # fmt: skip
    def _compute_progress(self) -> None:
        for order in self:
            lines = order.line_ids.filtered("counts")
            order.receipt_state = progress(lines, "quantity_received")
            order.bill_state = progress(lines, "quantity_billed")

    @api.depends("line_ids.quantity_missing", "line_ids.expected_date")
    def _compute_due_date(self) -> None:
        for order in self:
            days = [line.expected_date for line in order.line_ids if line.quantity_missing]
            order.due_date = min((day for day in days if day), default=False)

    @api.depends("due_date")
    def _compute_is_late(self) -> None:
        today = fields.Date.today(self)
        for order in self:
            order.is_late = bool(order.due_date and order.due_date < today)

    @api.private
    def _search_is_late(self, operator: str, value: Any) -> list[Any]:
        if operator not in ("=", "!="):
            raise ValueError(f"is_late: operator {operator!r} is not supported")
        today = fields.Date.today(self)
        if bool(value) == (operator == "="):
            return [("due_date", "<", today)]
        return ["|", ("due_date", "=", False), ("due_date", ">=", today)]

    @api.depends("line_ids.spent", "line_ids.counts")
    def _compute_spent(self) -> None:
        for order in self:
            order.spent = amounts.add(order.line_ids.filtered("counts").mapped("spent"))

    # ------------------------------------------------------------ prices of suppliers
    @api.private
    def _supplier_prices(self, lines: Any) -> list[Any]:
        """What this supplier is known to ask for each line: the row with the largest *From
        quantity* that fits, or none."""
        products = lines.mapped("product_id")
        rows = self.env["catalog.supplier"].sudo()
        found: dict[int, list[Any]] = {}
        if self.contact_id and products:
            for row in rows.search([("contact_id", "=", self.contact_id.id),
                                    ("product_id", "in", products.ids)]):  # fmt: skip
                found.setdefault(row.product_id.id, []).append(row)
        chosen = []
        for line in lines:
            quantity = float(amounts.exact(line.quantity or 0.0) * self._per_product(line))
            fits = [row for row in found.get(line.product_id.id, ())
                    if (row.min_quantity or 0.0) <= quantity]  # fmt: skip
            chosen.append(max(fits, key=lambda row: row.min_quantity or 0.0) if fits else rows)
        return chosen

    @api.private
    def _per_product(self, line: Any) -> Decimal:
        """How many of the product's unit one of the unit of the line is."""
        unit = line.product_id.sudo().unit_id
        return line.unit_id.sudo()._ratio(unit) if line.unit_id and unit else Decimal(1)

    @api.private
    def _prices_of(self, lines: Any) -> list[tuple[float, float, Any]]:
        """The last price of the supplier, else what the product costs, in the unit of the line
        and the currency of the order."""
        none, answer = self.env["catalog.price.rule"], []
        for line, row in zip(lines, self._supplier_prices(lines), strict=True):
            product = line.product_id.sudo()
            price, currency = (row.price, row.currency_id) if row else (
                product.cost, product.currency_id)  # fmt: skip
            price = amounts.multiply(price or 0.0, self._per_product(line), step=FINE)
            own = self.currency_id.sudo()
            if price and own and currency and currency != own:
                price = currency.convert(price, own, self.company_id, self.date)
            answer.append((price, 0.0, none))
        return answer

    @api.private
    def _fill_lines(self, lines: Any, again: bool = False) -> None:
        super()._fill_lines(lines, again)  # type: ignore[misc]
        lines = lines.filtered(lambda line: line.product_id and not line.price_manual)
        self._write_lines(lines, [
            {"supplier_price_id": row.id or False, "days": row.days or 0}
            for row in self._supplier_prices(lines)
        ])  # fmt: skip

    @api.private
    def _remember(self) -> None:
        """What was ordered is what each supplier asks from now on: price, days and currency, on
        the row for that quantity."""
        rows = self.env["catalog.supplier"].sudo()
        known: dict[tuple[int, int], list[Any]] = {}
        contacts, products = self.mapped("contact_id").ids, self.mapped("line_ids.product_id").ids
        for row in rows.search([("contact_id", "in", contacts), ("product_id", "in", products)]):
            known.setdefault((row.contact_id.id, row.product_id.id), []).append(row)
        change: dict[int, dict[str, Any]] = {}
        new: dict[tuple[int, int], dict[str, Any]] = {}
        for order in self:
            for line in order.line_ids.filtered(lambda one: one.counts and one.product_id):
                if not line.price:
                    continue
                per = order._per_product(line)
                net = amounts.multiply(line.price, 100 - amounts.exact(line.discount or 0.0),
                                       Decimal("0.01") / per, step=FINE)  # fmt: skip
                vals = {"price": net, "currency_id": order.currency_id.id,
                        **({"days": line.days} if line.days else {})}  # fmt: skip
                key = (order.contact_id.id, line.product_id.id)
                quantity = float(amounts.exact(line.quantity or 0.0) * per)
                fits = [row for row in known.get(key, ()) if (row.min_quantity or 0.0) <= quantity]
                if fits:
                    row = max(fits, key=lambda one: one.min_quantity or 0.0)
                    change[row.id] = vals
                else:
                    new[key] = {"contact_id": key[0], "product_id": key[1], **vals}
        for row_id, vals in change.items():
            row = rows.browse(row_id)
            if any((row[name].id if name == "currency_id" else row[name]) != value
                   for name, value in vals.items()):  # fmt: skip
                row.write(vals)
        rows.create(list(new.values()))

    @api.private
    def _last_currency(self) -> Any:
        """What this supplier was paid in the last time."""
        last = self.sudo().search(
            [("contact_id", "=", self.contact_id.id), ("company_id", "=", self.company_id.id),
             ("state", "=", "ordered")], order="id desc", limit=1
        ) if self.contact_id else self.browse()  # fmt: skip
        return last.currency_id

    @api.onchange("contact_id")
    def _onchange_contact(self) -> None:
        self.currency_id = self._last_currency() or self.currency_id
        super()._onchange_contact()  # type: ignore[misc]

    @api.onchange("user_id")
    def _onchange_user(self) -> None:
        """A buyer buys for their team."""
        teams = self.env["org.team"]._teams_of([self.user_id.id] if self.user_id else [])
        self.team_id = teams.get(self.user_id.id) or self.team_id

    # ------------------------------------------------------------ writing
    @api.private
    def _check_open(self) -> None:
        if self._by_server():
            return
        closed = self.filtered(lambda order: order.state not in OPEN)
        if closed:
            raise UserError(_("{order} is not open any more. Use “Change” to make a new version "
                              "of it.", order=closed[0].name))  # fmt: skip
        self._check_not_waiting()

    def create(self, vals_list: Any) -> Any:
        rows = [dict(vals) for vals in vals_list]
        unnamed = [vals for vals in rows if not vals.get("name") or vals["name"] == "New"]
        if unnamed:  # one sequence update for the whole batch
            sequence = self.env["sys.sequence"].sudo()
            numbers = sequence.next_many_by_code("purchasing.order", len(unnamed))
            for vals, number in zip(unnamed, numbers, strict=True):
                vals["name"] = number
        # orders from elsewhere come in the state they had, once their lines are there
        states = [(vals.pop("state", None) or "draft", vals.pop("date_ordered", None))
                  for vals in rows]  # fmt: skip
        orders = super().create(rows)
        for order, vals in zip(orders, rows, strict=True):
            currency = order._last_currency() if not vals.get("currency_id") else None
            if currency and currency != order.currency_id:
                order.write({"currency_id": currency.id})
        outside = [order.id for order, (state, _day) in zip(orders, states, strict=True)
                   if state == "ordered"]  # fmt: skip
        self.browse(outside)._approval_check_made()
        groups: dict[Any, list[int]] = {}
        for order, (state, day) in zip(orders, states, strict=True):
            if state != "draft":
                day = (day or order.date) if state == "ordered" else False
                groups.setdefault((state, day), []).append(order.id)
        for (state, day), ids in groups.items():
            self.browse(ids)._put({"state": state, "date_ordered": day})
        return orders

    def write(self, vals: Any) -> bool:
        vals = dict(vals)
        if not self._by_server():
            for name in BY_BUTTONS & vals.keys():
                field = self._fields[name]
                if all(field.convert_to_cache(vals[name], order) ==
                       field.convert_to_cache(order[name], order) for order in self):  # fmt: skip
                    del vals[name]
                else:
                    raise UserError(_("The status, the version and the day of an order follow "
                                      "from its buttons."))  # fmt: skip
            if not LOCKED.isdisjoint(vals):
                self._check_open()
        return super().write(vals)

    def unlink(self) -> bool:
        kept = self.filtered(lambda order: order.state == "ordered")
        if kept:
            raise UserError(_("Cancel {order} before you delete it.", order=kept[0].name))
        return super().unlink()

    @api.constrains("state", "line_ids")
    def _check_lines(self) -> None:
        for order in self:
            if order.state == "ordered" and not order.line_ids.filtered("counts"):
                raise UserError(_("{order} has no products.", order=order.name))

    # ------------------------------------------------------------ the way of an order
    @api.tool(confirm=True)
    @api.batch_action("Order", icon="check", sequence=1)
    def action_order(self) -> bool:
        """Order what the supplier offers. It goes on once it is approved, where a rule asks."""
        ready = self._approved("action_order")
        ready._enter("ordered", (*OPEN, "unchosen"), {"date_ordered": fields.Date.today(self)})
        ready._subscribe({order.id: order.contact_id.ids for order in ready})
        ready._remember()
        ready._ordered()
        return True

    @api.private
    def _ordered(self) -> None:
        """These orders have just gone out: the place for what other modules do then. Orders
        brought in as ordered do not pass here."""
        self.mapped("request_id")._settle()

    @api.tool(confirm=True)
    @api.batch_action("Mark as asked", icon="mail", sequence=2)
    def action_mark_asked(self) -> bool:
        """The supplier has the request, by another way than this app."""
        self._enter("asked", ("draft",))
        return True

    @api.tool(confirm=True)
    def action_mark_answered(self) -> bool:
        """The answer of the supplier is typed in."""
        self._enter("answered", ("draft", "asked"))
        return True

    @api.tool(confirm=True)
    @api.batch_action("Cancel orders", icon="close", confirm="Cancel these orders?", sequence=8)
    def action_cancel(self) -> bool:
        """Cancel requests, and orders nothing came or was billed of."""
        for order in self:
            if {order.receipt_state, order.bill_state} != {"nothing"}:
                raise UserError(_("Something of {order} is received or billed already.",
                                  order=order.name))  # fmt: skip
        self._enter("cancelled", (*OPEN, "ordered", "unchosen"))
        self._withdraw_approvals()
        return True

    @api.private
    def _withdraw_approvals(self) -> None:
        for request in self._approval_requests().values():
            if request.state == "waiting":
                request._close("withdrawn")

    def action_revise(self) -> bool:
        """Change what was ordered: keep the printed order here, and start the next version."""
        self.check_access("write")
        for order in self.filtered(lambda order: order.state not in OPEN):
            sent = order.state == "ordered"
            if sent:
                content, name = order._print()
                order._message_post(
                    body_html=f"<p>{_('Version {number}, as it was ordered.', number=order.version)}</p>",
                    attachments=[(name, content)], notify_followers=False,
                )  # fmt: skip
            order._put({"state": "draft", "date_ordered": False, "version": order.version + sent})
        return True

    @api.tool(confirm=True)
    @api.batch_action("Mark as billed", icon="file", sequence=5)
    def action_bill(self) -> bool:
        """The bill for everything of these orders is there."""
        self.check_access("write")
        if any(order.state != "ordered" for order in self):
            raise UserError(_("Only what is ordered is billed."))
        lines = self.mapped("line_ids").filtered("counts")
        lines._write_each([{"quantity_billed": line.quantity} for line in lines])
        return True

    @api.private
    def _approval_kind(self) -> str:
        return _("Purchase order")

    @api.private
    def _message_contacts(self) -> dict[int, list[int]]:
        return {order.id: [order.contact_id.id] for order in self if order.contact_id}

    # ------------------------------------------------------------ on paper
    @api.batch_action("Print", icon="print", access="read", sequence=6)
    @api.readonly
    def action_print(self) -> dict[str, Any]:
        """The client action printing the orders."""
        return {"type": "report", "report": "purchasing.report_order", "res_ids": self.ids}

    @api.private
    def _print(self) -> tuple[bytes, str]:
        action = self.env["sys.action"]._by_report("purchasing.report_order")
        content, name, _mimetype = action._render_report(self.ids, "pdf")
        return content, name

    @api.private
    def _title(self) -> str:
        """What the document is called: its kind, number and version."""
        kind = _("Order {name}", name=self.name) if self.state == "ordered" else _(
            "Request {name}", name=self.name)  # fmt: skip
        return (
            f"{kind} ({_('version {number}', number=self.version)})" if self.version > 1 else kind
        )

    @report(id="report_order", name="Request or purchase order",
            filename=lambda orders: f"{orders.name}.pdf")  # fmt: skip
    def report_order(self) -> Any:
        return report.document(
            report.for_each(
                self, lambda order: report.page(*order._page(), company=order.company_id)
            )
        )

    @api.private
    def _printed(self) -> Any:
        """The lines a supplier sees: not those ordered from somebody else."""
        return self.line_ids.filtered(lambda line: not line.left_out)

    @api.private
    def _page(self) -> list[Any]:
        """The parts of the printed document. A request shows no prices: a supplier names
        theirs. Modules add their parts."""
        ordered, lines = self.state == "ordered", self._printed()
        cols, heads = ["label"], [_("Description")]
        if any(line.supplier_code for line in lines):
            cols, heads = [*cols, "supplier_code"], [*heads, _("Your reference")]
        cols, heads = [*cols, "quantity", "unit_id"], [*heads, _("Quantity"), _("Unit")]
        facts = ["date", "answer_until"]
        if ordered:
            lines = lines.filtered(lambda line: not line.no_offer)
            facts = ["date_ordered", "expected_date"]
            cols, heads = [*cols, "price"], [*heads, _("Price")]
            if any(line.discount for line in lines):
                cols, heads = [*cols, "discount"], [*heads, _("Discount (%)")]
            cols, heads = [*cols, "untaxed"], [*heads, _("Amount")]
        facts += ["user_id", "supplier_reference"]
        return [
            report.columns(
                report.address(self.contact_id),
                report.fields(self, [name for name in facts if self[name]]),
            ),
            report.spacer(4),
            report.title(self._title()),
            report.text(self.intro) if self.intro else None,
            report.table(lines, cols, heads, self._span if ordered else self._plain_span),
            *([report.totals(self, ["untaxed", "tax_amount", "total"])] if ordered else [
                report.text(_("Please tell us your prices without taxes and how soon you "
                              "deliver."))]),
            *([report.spacer(4), report.text(self.terms)] if self.terms and ordered else []),
        ]  # fmt: skip

    @api.private
    def _plain_span(self, line: Any) -> Any:
        """A section or a note across the table, without an amount."""
        if line.kind not in ("section", "note"):
            return None
        return report.span(line.description or "", "", bold=line.kind == "section")

    # ------------------------------------------------------------ views
    @view(id="order_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("name"), ui.field("date"), ui.field("contact_id"),
            ui.field("supplier_reference", optional="hide"),
            ui.field("request_id", optional="hide"),
            ui.field("user_id", widget="many2one_avatar"), ui.field("team_id", optional="hide"),
            ui.field("answer_until", optional="hide"), ui.field("date_ordered", optional="hide"),
            ui.field("due_date", optional="show"), ui.field("is_late", optional="hide"),
            ui.field("untaxed", sum="Without taxes", optional="hide"),
            ui.field("total", sum="Total"), ui.field("state", widget="badge"),
            ui.field("receipt_state", optional="show"), ui.field("bill_state", optional="hide"),
            ui.field("approval_state", optional="hide"),
            ui.field("activity_date", optional="hide"), ui.custom_fields(),
        )  # fmt: skip

    @view(id="order_kanban", type="kanban")
    def _view_kanban(self) -> Any:
        return ui.kanban(
            ui.div(ui.field("name"), class_="md-card-title"),
            ui.field("contact_id"),
            ui.div(ui.field("total"), ui.field("date"), class_="md-card-meta"),
            ui.div(ui.field("is_late", widget="badge", options={"tone": "red"},
                            invisible="not is_late"),
                   class_="md-card-tags", invisible="not is_late"),
            ui.div(ui.field("activity_summary"), ui.field("activity_state", widget="badge"),
                   invisible="not activity_state", class_="md-card-meta"),
            ui.field("user_id", widget="many2one_avatar"),
            default_group_by="state", sum="total", quick_create=False,
        )  # fmt: skip

    @view(id="order_form", type="form")
    def _view_form(self) -> Any:
        closed = "state not in ('draft', 'asked', 'answered')"
        return ui.form(
            ui.header(
                ui.button("action_send", string="Send",
                          invisible="state not in ('draft', 'asked', 'ordered') or not id"),
                ui.button("action_order", string="Order", class_="md-primary",
                          invisible="state in ('ordered', 'cancelled') or not id "
                                    "or approval_state == 'waiting'"),
                ui.button("action_receive", string="Receive", class_="md-primary",
                          invisible="state != 'ordered' or receipt_state == 'all'"),
                ui.button("action_ask_late", string="Ask about it", invisible="not is_late"),
                ui.button("action_mark_asked", string="Mark as asked",
                          invisible="state != 'draft' or not id"),
                ui.button("action_mark_answered", string="Answer is in",
                          invisible="state != 'asked'"),
                ui.button("action_open_online", string="Supplier's page",
                          invisible="state not in ('asked', 'answered', 'ordered')"),
                ui.button("action_revise", string="Change",
                          invisible="state not in ('ordered', 'unchosen', 'cancelled')",
                          confirm="Make a new version? The printed order stays in the messages."),
                ui.button("action_cancel", string="Cancel", confirm="Cancel this order?",
                          invisible="state == 'cancelled' or not id"),
                ui.field("state", widget="statusbar",
                         options={"visible": ["draft", "asked", "answered", "ordered"]}),
            ),
            ui.sheet(
                ui.field("approval_state", invisible=True), ui.field("is_late", invisible=True),
                ui.group(
                    ui.field("approval_note", nolabel=True),
                    ui.button("action_approval_open", string="Open the request"),
                    ui.button("action_approval_take_back", string="Take the request back",
                              invisible="approval_state != 'waiting'"),
                    name="approval", string="Approval", invisible="not approval_note",
                ),
                ui.stat_buttons(
                    ui.stat_button("purchasing.action_order_links", type="action",
                                   string="Private links", icon="link",
                                   count="link_count", invisible="not link_count"),
                ),
                ui.group(
                    ui.group(
                        ui.field("contact_id", widget="many2one_avatar",
                                 options={"image": "image"}, readonly=closed),
                        ui.field("supplier_reference"),
                        ui.field("request_id", invisible="not request_id"),
                        ui.custom_fields(), name="main",
                    ),
                    ui.group(
                        ui.field("date", readonly=closed),
                        ui.field("answer_until", invisible="state == 'ordered'"),
                        ui.field("date_ordered", invisible="not date_ordered"),
                        ui.field("expected_date", invisible="state == 'draft'"),
                        ui.field("due_date", invisible="not due_date"),
                        ui.field("currency_id", readonly=closed),
                        ui.field("version", invisible="version < 2"),
                        name="terms",
                    ),
                ),
                ui.notebook(
                    ui.page("Lines",
                        ui.field("line_ids",
                            ui.list(
                                ui.field("sequence", widget="handle"),
                                ui.field("kind", column_invisible=True),
                                ui.field("product_id", domain="[('can_buy', '=', True)]"),
                                ui.field("option_ids", widget="many2many_tags", optional="hide",
                                         domain="[('id', 'in', allowed_option_ids)]"),
                                ui.field("allowed_option_ids", column_invisible=True),
                                ui.field("description"),
                                ui.field("quantity"), ui.field("unit_id", optional="hide"),
                                ui.field("price"),
                                ui.field("price_manual", column_invisible=True),
                                ui.field("discount", optional="hide"), ui.field("days"),
                                ui.field("remark", optional="show"),
                                ui.field("no_offer", optional="hide"),
                                ui.field("left_out", optional="hide"),
                                ui.field("tax_ids", widget="many2many_tags", optional="hide"),
                                ui.field("untaxed"), ui.custom_fields(),
                                editable="bottom",
                                text_rows={"by": "kind", "text": "description",
                                           "headings": ["section"], "notes": ["note"]},
                            ),
                            readonly=closed, nolabel=True),
                        ui.group(
                            ui.group(ui.field("tax_summary", invisible="not tax_summary"),
                                     name="insight"),
                            ui.group(ui.field("untaxed"), ui.field("tax_amount"),
                                     ui.field("total"), name="totals"),
                        ),
                        name="lines"),
                    ui.page("Received and billed",
                        ui.group(
                            ui.group(ui.field("receipt_state"),
                                     ui.button("action_receive_all", string="All is here",
                                               invisible="receipt_state == 'all'"),
                                     name="receiving"),
                            ui.group(ui.field("bill_state"),
                                     ui.button("action_bill", string="All is billed",
                                               invisible="bill_state == 'all'"),
                                     name="billing"),
                        ),
                        ui.field("ordered_ids", ui.list(
                            ui.field("label", readonly=True), ui.field("quantity", readonly=True),
                            ui.field("unit_id", readonly=True), ui.field("quantity_received"),
                            ui.field("quantity_missing", readonly=True),
                            ui.field("expected_date", readonly=True),
                            ui.field("quantity_billed"),
                            editable="bottom", create=False, delete=False,
                        ), nolabel=True),
                        ui.field("receipt_ids", nolabel=True, readonly=True,
                                 invisible="not receipt_ids"),
                        name="progress", invisible="state != 'ordered'"),
                    ui.page("Texts",
                        ui.group(ui.field("intro", readonly=closed),
                                 ui.field("terms", readonly=closed), name="texts"),
                        name="texts"),
                    ui.page("Other", ui.group(
                        ui.group(ui.field("user_id", widget="many2one_avatar"),
                                 ui.field("team_id"),
                                 ui.field("company_id", readonly=closed), name="ours"),
                    ), name="other"),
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
            date_start="due_date", color="state", quick_create=False,
        )  # fmt: skip

    @view(id="order_pivot", type="pivot")
    def _view_pivot(self) -> Any:
        return ui.pivot(ui.field("contact_id"), ui.field("state", role="column"),
                        ui.field("untaxed", role="measure"))  # fmt: skip

    @view(id="order_graph", type="graph")
    def _view_graph(self) -> Any:
        return ui.graph(ui.field("date", interval="month"), ui.field("state"),
                        ui.field("untaxed", role="measure"))  # fmt: skip

    @view(id="purchasing_dashboard", type="dashboard")
    def _view_dashboard(self) -> Any:
        ordered = {"domain": [("state", "=", "ordered")], "date": "date_ordered"}
        lines = {"model": "purchasing.order.line", "domain": [("ordered", "=", True)],
                 "date": "date", "last": "12 months", "width": 2}  # fmt: skip
        return ui.dashboard(
            ui.kpi("Spent this month", name="spent", measure="spent",
                   action="purchasing.action_orders", **ordered),
            ui.kpi("Orders this month", name="orders", action="purchasing.action_orders",
                   **ordered),
            ui.kpi("Late deliveries", name="late", domain=[("is_late", "=", True)],
                   action="purchasing.action_orders"),
            ui.kpi("Waiting for an answer", name="asked", domain=[("state", "=", "asked")],
                   action="purchasing.action_orders"),
            ui.tile("Spent by month",
                    ui.graph(ui.field("date_ordered"), ui.field("spent", role="measure")),
                    name="by_month", last="12 months", width=2, **ordered),
            ui.tile("Suppliers",
                    ui.pivot(ui.field("contact_id"), ui.field("spent", role="measure"),
                             ui.field("days_late", role="measure", aggregate="avg"), default_order="spent desc",
                             limit=6), name="suppliers", **lines),
            ui.tile("Categories",
                    ui.pivot(ui.field("category_id"), ui.field("spent", role="measure"),
                             default_order="spent desc", limit=6), name="categories", **lines),
            ui.tile("Products",
                    ui.pivot(ui.field("product_id"), ui.field("spent", role="measure"),
                             ui.field("quantity", role="measure"), default_order="spent desc",
                             limit=6), name="products", **lines),
            ui.tile("Next deliveries",
                    ui.list(ui.field("name"), ui.field("contact_id"), ui.field("due_date"),
                            ui.field("receipt_state"), limit=6, default_order="due_date, id"),
                    domain=[("due_date", "!=", False)], width=2, name="next"),
            ui.tile("Answers to compare",
                    ui.list(ui.field("name"), ui.field("subject"), ui.field("answer_until"),
                            ui.field("answers"), limit=6, default_order="answer_until, id"),
                    model="purchasing.request", domain=[("state", "=", "asked")], width=2,
                    name="requests"),
        )  # fmt: skip

    @view(id="order_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name", filter_domain="['|', '|', ('name', 'ilike', self), "
                                           "('supplier_reference', 'ilike', self), "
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
            ui.filter("open", "Requests", domain=[("state", "in", list(OPEN))]),
            ui.filter("orders", "Orders", domain=[("state", "=", "ordered")]),
            ui.filter("to_approve", "Wait for approval",
                      domain=[("approval_state", "=", "waiting")]),
            ui.separator(),
            ui.filter("late_delivery", "Late deliveries", domain=[("is_late", "=", True)]),
            ui.filter("to_receive", "To receive",
                      domain=[("state", "=", "ordered"), ("receipt_state", "!=", "all")]),
            ui.filter("to_bill", "To bill",
                      domain=[("state", "=", "ordered"), ("bill_state", "!=", "all")]),
            ui.separator(),
            ui.filter("late", "Late activities", domain=[("activity_state", "=", "overdue")]),
            ui.group_by("state"), ui.group_by("contact_id"), ui.group_by("user_id"),
            ui.group_by("team_id"), ui.group_by("date"), ui.group_by("request_id"),
        )  # fmt: skip
