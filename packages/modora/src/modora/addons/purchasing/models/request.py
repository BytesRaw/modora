# SPDX-License-Identifier: Apache-2.0
"""What is needed, asked of several suppliers, and their answers side by side.

Asking makes one ``purchasing.order`` for each supplier. The comparison picks one answer for
each line; *Order* turns the picks into one order for each supplier they are from.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from typing import Any

from modora import _, ui, view
from modora.exceptions import UserError
from modora.orm import Command, api, fields, models
from modora.tools import amounts
from modora.tools.formatting import format_amount, format_field

from .order import OPEN

STATES = [("draft", "Draft"), ("asked", "Asked"), ("done", "Ordered"), ("cancelled", "Cancelled")]
OFFERS = ("given", "remembered")
COPIED = ("product_id", "description", "quantity", "unit_id", "sequence")


class PurchasingRequest(models.Model):
    _name = "purchasing.request"
    _inherit = "mail.thread"
    _description = "Purchase request"
    _order = "id desc"
    _search_fields = ("name", "subject")
    _custom_fields = True

    name = fields.Char(string="Number", required=True, default="New", index=True, copy=False)
    subject = fields.Char(string="What for", tracking=True)
    state = fields.Selection(STATES, string="Status", default="draft", required=True, index=True,
                             readonly=True, copy=False, tracking=True)  # fmt: skip
    user_id = fields.Many2one("auth.user", string="Buyer", index=True, tracking=True,
                              default=lambda self: self.env.uid, ondelete="set null")  # fmt: skip
    team_id = fields.Many2one(
        "org.team", string="Team", index=True, ondelete="set null",
        default=lambda self: self.env["org.team"]._teams_of([self.env.uid]).get(self.env.uid, False),
    )  # fmt: skip
    company_id = fields.Many2one("org.company", string="Company", required=True,
                                 default=lambda self: self.env.company.id or False,
                                 ondelete="restrict")  # fmt: skip
    supplier_ids = fields.Many2many("contact.contact", string="Suppliers",
                                    relation="purchasing_request_supplier_rel",
                                    help="Each is asked on their own and sees nothing of the "
                                         "others.")  # fmt: skip
    answer_until = fields.Date(
        string="Answer by", copy=False,
        default=lambda self: fields.Date.today(self) + timedelta(
            days=self.env.company.purchasing_answer_days or 7),
    )  # fmt: skip
    intro = fields.Text(string="Introduction", help="Printed above the lines.")
    line_ids = fields.One2many("purchasing.request.line", "request_id", string="What is needed",
                               copy=True)  # fmt: skip
    order_ids = fields.One2many("purchasing.order", "request_id", string="Answers", readonly=True,
                                copy=False)  # fmt: skip
    answers = fields.Char(string="Answered", compute="_compute_answers")
    somebody_to_ask = fields.Boolean(string="Somebody to ask", compute="_compute_somebody_to_ask")
    comparison = fields.Json(compute="_compute_comparison")

    def _compute_display_name(self) -> None:
        for request in self:
            parts = (request.name, request.subject)
            request.display_name = ": ".join(part for part in parts if part)

    @api.depends("order_ids.state")
    def _compute_answers(self) -> None:
        for request in self:
            orders = request.sudo().order_ids.filtered(lambda order: order.state != "cancelled")
            there = orders.filtered(lambda order: order.state not in ("draft", "asked"))
            request.answers = _("{count} of {total}", count=len(there), total=len(orders))

    @api.depends("state", "supplier_ids", "order_ids.state")
    def _compute_somebody_to_ask(self) -> None:
        """Whether a supplier was not asked yet."""
        for request in self:
            orders = request.sudo().order_ids.filtered(lambda order: order.state != "cancelled")
            request.somebody_to_ask = request.state == "draft" or (
                request.state == "asked"
                and (
                    any(order.state == "draft" for order in orders)
                    or bool(request.supplier_ids - orders.mapped("contact_id"))
                )
            )

    # ------------------------------------------------------------ writing
    def create(self, vals_list: Any) -> Any:
        rows = [dict(vals) for vals in vals_list]
        unnamed = [vals for vals in rows if not vals.get("name") or vals["name"] == "New"]
        if unnamed:
            sequence = self.env["sys.sequence"].sudo()
            numbers = sequence.next_many_by_code("purchasing.request", len(unnamed))
            for vals, number in zip(unnamed, numbers, strict=True):
                vals["name"] = number
        return super().create(rows)

    @api.private
    def _check_draft(self) -> None:
        for request in self:
            if request.state != "draft":
                raise UserError(_("{request} is asked already. Use “Change” first: the suppliers "
                                  "are then asked again.", request=request.name))  # fmt: skip

    def unlink(self) -> bool:
        self.check_access("unlink")
        if any(order.state == "ordered" for order in self.sudo().mapped("order_ids")):
            raise UserError(_("Something was ordered for this request: it stays."))
        self.sudo().mapped("order_ids").unlink()
        return super().unlink()

    # ------------------------------------------------------------ asking
    @api.private
    def _open_orders(self) -> Any:
        return self.order_ids.filtered(lambda order: order.state in OPEN)

    @api.private
    def _spread(self) -> Any:
        """One order for each supplier, with what is needed now. Prices typed or answered for a
        line that did not change stay."""
        self.ensure_one()
        self.check_access("write")
        if not self.line_ids:
            raise UserError(_("Say what you need first."))
        if not self.supplier_ids:
            raise UserError(_("Choose the suppliers to ask."))
        lines = self.env["purchasing.order.line"]
        asked = self.order_ids.filtered(lambda order: order.state != "cancelled")
        for order in asked.filtered(lambda order: order.state in OPEN):
            known = {
                line.request_line_id.id: line for line in order.line_ids if line.request_line_id
            }
            for needed in self.line_ids:
                line, vals = known.get(needed.id), needed._as_asked()
                if line is None:
                    lines.create({**vals, "order_id": order.id})
                    continue
                now = {
                    name: line[name].id if name.endswith("_id") else line[name] for name in COPIED
                }
                other = {
                    name: vals[name]
                    for name in COPIED
                    if (vals[name] or False) != (now[name] or False)
                }
                if other:
                    line.write(other)
        new = self.supplier_ids - asked.mapped("contact_id")
        return self.env["purchasing.order"].create([
            {"contact_id": supplier.id, "request_id": self.id, "user_id": self.user_id.id,
             "team_id": self.team_id.id, "company_id": self.company_id.id, "intro": self.intro,
             "answer_until": self.answer_until,
             "line_ids": [Command.create(line._as_asked()) for line in self.line_ids]}
            for supplier in new
        ])  # fmt: skip

    def action_ask(self) -> dict[str, Any]:
        """Make a request for each supplier, and write to those who have none yet."""
        self.ensure_one()
        self._spread()
        self.state = "asked"
        waiting = self.order_ids.filtered(lambda order: order.state == "draft")
        if not waiting:
            raise UserError(_("Every supplier is asked already."))
        return waiting.action_send()

    @api.tool(confirm=True)
    def action_make(self) -> bool:
        """Make a request for each supplier without writing to them: to compare with the prices
        of before, or to type in what they say on the phone."""
        for request in self:
            request._spread()
            request.state = "asked"
        return True

    def action_change(self) -> bool:
        """Change what is needed: the requests of the suppliers follow when they are asked."""
        self.check_access("write")
        for request in self:
            for order in request._open_orders():
                order._check_not_waiting()
                order._put({"state": "draft"})
            request.state = "draft"
        return True

    @api.tool(confirm=True)
    def action_cancel(self) -> bool:
        """Nothing is ordered (any more) for these requests."""
        self.check_access("write")
        for request in self:
            request._open_orders().action_cancel()
            request.state = "cancelled"
        return True

    def action_close(self) -> bool:
        """What is ordered is enough: the other answers were not chosen."""
        self.check_access("write")
        self._finish()
        return True

    def action_reopen(self) -> bool:
        """Compare the answers again."""
        self.check_access("write")
        for request in self:
            request.order_ids.filtered(lambda order: order.state == "unchosen")._put(
                {"state": "answered"}
            )
            request.state = "asked" if request.order_ids else "draft"
        return True

    @api.private
    def _finish(self) -> None:
        for request in self.sudo():
            rest = request._open_orders()
            rest._withdraw_approvals()
            rest._put({"state": "unchosen"})
            request.state = "done"

    @api.private
    def _settle(self) -> None:
        """An order for these requests went out: when nothing is left to order, the other
        answers were not chosen."""
        for request in self.sudo():
            if request.state != "asked":
                continue
            ordered = request.order_ids.filtered(lambda order: order.state == "ordered")
            there = ordered.mapped("line_ids").filtered("counts").mapped("request_line_id")
            if request.line_ids <= there:
                request._finish()

    # ------------------------------------------------------------ side by side
    @api.private
    def _offers(self) -> dict[int, dict[int, Any]]:
        """``{line of the request: {order: its line}}`` of all that is not cancelled."""
        found: dict[int, dict[int, Any]] = defaultdict(dict)
        orders = self.sudo().order_ids.filtered(lambda order: order.state != "cancelled")
        for line in orders.sorted("id").mapped("line_ids"):
            if line.request_line_id:
                found[line.request_line_id.id][line.order_id.id] = line
        return found

    @api.private
    def _costs(self, lines: Any) -> dict[int, float]:
        """What each line comes to in the company's currency, without taxes."""
        currency, found = self.company_id.currency_id.sudo(), {}
        for line, rate in zip(lines, lines._company_rates(), strict=True):
            amount = line.untaxed or 0.0
            found[line.id] = amount if rate is None else currency.round(amount * rate)
        return found

    @api.depends("order_ids.state", "order_ids.line_ids.picked", "order_ids.line_ids.untaxed")
    def _compute_comparison(self) -> None:
        for request in self:
            request.comparison = request._compare() if request.id else False

    @api.private
    def _compare(self) -> dict[str, Any] | bool:
        """The table of the comparison, as text in the user's language."""
        orders = self.sudo().order_ids.filtered(lambda one: one.state != "cancelled").sorted("id")
        if not orders:
            return False
        offers, lines = self._offers(), orders.mapped("line_ids")
        costs, currency = self._costs(lines), self.company_id.currency_id.sudo()

        def money(amount: float) -> str:
            return format_amount(amount, currency, self.env.lang)

        rows, picked, count = [], [], 0
        for needed in self.line_ids:
            cells, offered = [], []
            for order in orders:
                line = offers.get(needed.id, {}).get(order.id)
                kind = line._offer() if line else "none"
                if line and kind in OFFERS:
                    offered.append(line)
                cells.append({
                    "order": order.id, "line": line.id if line else None, "kind": kind,
                    "total": money(costs[line.id]) if line and kind in OFFERS else "",
                    "price": order._money(line.price or 0.0) if line and kind in OFFERS else "",
                    "days": line.days or 0 if line else 0, "remark": line.remark or "" if line else "",
                    "picked": bool(line and line.picked and order.state in OPEN),
                    "ordered": bool(line and line.ordered),
                    "open": order.state in OPEN and order.approval_state != "waiting",
                })  # fmt: skip
            best = min((costs[line.id] for line in offered), default=None)
            soon = min((line.days for line in offered if line.days), default=None)
            for cell in cells:
                if cell["kind"] in OFFERS:
                    cell["cheapest"] = len(offered) > 1 and costs[cell["line"]] == best
                    cell["fastest"] = len(offered) > 1 and bool(soon) and cell["days"] == soon
            mine = [cell["line"] for cell in cells if cell["picked"] or cell["ordered"]]
            count += bool(mine)
            picked += [costs[line_id] for line_id in mine]
            rows.append({
                "id": needed.id, "label": needed._short(), "cells": cells,
                "quantity": f"{needed.quantity or 0.0:g} {needed.unit_id.name or ''}".strip(),
            })  # fmt: skip
        suppliers = []
        for order in orders:
            own = order.line_ids.filtered(
                lambda one: one.request_line_id and one._offer() in OFFERS
            )
            suppliers.append({
                "id": order.id, "name": order.contact_id.display_name, "number": order.name,
                "state": order.state, "status": format_field(order, "state"),
                "note": order.approval_note or "",
                "offers": _("{count} of {total}", count=len(own), total=len(self.line_ids)),
                "total": money(amounts.add([costs[line.id] for line in own])) if own else "",
                "days": max((line.days or 0 for line in own), default=0),
            })  # fmt: skip
        return {
            "suppliers": suppliers, "rows": rows, "open": self.state == "asked",
            "picked": _("{count} of {total} chosen, {amount}", count=count, total=len(rows),
                        amount=money(amounts.add(picked))),
            "ready": any(cell["picked"] for row in rows for cell in row["cells"]),
        }  # fmt: skip

    @api.private
    def _check_comparing(self) -> None:
        self.ensure_one()
        self.check_access("write")
        if self.state != "asked":
            raise UserError(_("Answers are chosen while the request is open."))

    @api.private
    def _choosable(self) -> dict[int, list[Any]]:
        """The offers that can be chosen for each line; none for a line that is ordered."""
        found = {}
        for needed, by_order in self._offers().items():
            if not any(line.ordered for line in by_order.values()):
                found[needed] = [
                    line for line in by_order.values()
                    if line.order_id.state in OPEN and line._offer() in OFFERS
                ]  # fmt: skip
        return found

    @api.private
    def _choose(self, chosen: set[int]) -> None:
        lines = self.sudo().mapped("order_ids.line_ids")
        changed = lines.filtered(lambda line: bool(line.picked) != (line.id in chosen))
        changed.sudo()._write_each([{"picked": line.id in chosen} for line in changed])
        self.invalidate_recordset(["comparison"], flush=False)

    @api.tool(confirm=True)
    def action_pick(self, line_id: int, picked: bool = True) -> bool:
        """Choose the answer ``line_id`` (a line of one of the orders) for what it is about, or
        choose none."""
        self._check_comparing()
        for lines in self._choosable().values():
            if line_id in [line.id for line in lines]:
                row = {line.id for line in lines}
                before = {line.id for line in self.sudo().mapped("order_ids.line_ids")
                          if line.picked}  # fmt: skip
                self._choose((before - row) | ({line_id} if picked else set()))
                return True
        raise UserError(_("This answer cannot be chosen (any more)."))

    @api.tool(confirm=True)
    def action_pick_best(self, how: str = "cheapest") -> bool:
        """Choose for every line: the ``cheapest`` or the ``fastest`` answer, or all from the
        ``single`` supplier who offers the most, and of those the cheapest."""
        self._check_comparing()
        rows = [lines for lines in self._choosable().values() if lines]
        browse = self.env["purchasing.order.line"].sudo().browse
        costs = self._costs(browse([line.id for lines in rows for line in lines]))
        if how == "single":
            by_order: dict[int, list[Any]] = defaultdict(list)
            for lines in rows:
                for line in lines:
                    by_order[line.order_id.id].append(line)
            whole = min(by_order.values(), default=[], key=lambda lines: (
                -len(lines), amounts.add([costs[line.id] for line in lines])))  # fmt: skip
            self._choose({line.id for line in whole})
        elif how in ("cheapest", "fastest"):

            def rank(line: Any) -> tuple[Any, ...]:
                late = line.days or 10**6
                cost = costs[line.id]
                return (late, cost) if how == "fastest" else (cost, late)

            self._choose({min(lines, key=rank).id for lines in rows})
        else:
            raise UserError(_("Choose by cheapest, fastest or single."))
        return True

    @api.tool(confirm=True)
    def action_order(self) -> bool:
        """Order what was chosen: one order for each supplier it is from."""
        self._check_comparing()
        chosen = self.sudo().mapped("order_ids.line_ids").filtered(
            lambda line: line.picked and line.order_id.state in OPEN
        )  # fmt: skip
        if not chosen:
            raise UserError(_("Choose the answers to order first."))
        orders = self.env["purchasing.order"].browse(chosen.mapped("order_id").ids)
        orders._check_not_waiting()
        lines = orders.sudo().mapped("line_ids").filtered("request_line_id")
        lines.sudo()._write_each([{"left_out": line not in chosen} for line in lines])
        orders.action_order()
        self.invalidate_recordset(["comparison"], flush=False)
        return True

    # ------------------------------------------------------------ views
    @view(id="request_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("name"), ui.field("subject"),
            ui.field("supplier_ids", widget="many2many_tags"),
            ui.field("answer_until"), ui.field("answers"),
            ui.field("user_id", widget="many2one_avatar"), ui.field("team_id", optional="hide"),
            ui.field("company_id", optional="hide"), ui.field("state", widget="badge"),
            ui.custom_fields(),
        )  # fmt: skip

    @view(id="request_form", type="form")
    def _view_form(self) -> Any:
        closed = "state != 'draft'"
        return ui.form(
            ui.header(
                ui.button("action_ask", string="Ask the suppliers", class_="md-primary",
                          invisible="not somebody_to_ask or not id"),
                ui.button("action_make", string="Compare without asking",
                          invisible="state != 'draft' or not id"),
                ui.button("action_change", string="Change", invisible="state != 'asked'",
                          confirm="Change what is needed? The suppliers are then asked again."),
                ui.button("action_close", string="Nothing more to order",
                          invisible="state != 'asked'",
                          confirm="Close the request? Answers that are not ordered count as not "
                                  "chosen."),
                ui.button("action_reopen", string="Compare again",
                          invisible="state not in ('done', 'cancelled')"),
                ui.button("action_cancel", string="Cancel", confirm="Cancel this request?",
                          invisible="state not in ('draft', 'asked') or not id"),
                ui.field("state", widget="statusbar",
                         options={"visible": ["draft", "asked", "done"]}),
            ),
            ui.sheet(
                ui.field("somebody_to_ask", invisible=True),
                ui.stat_buttons(
                    ui.stat_button("purchasing.action_request_orders", type="action",
                                   string="Answers", icon="cart", counts=True),
                ),
                ui.group(
                    ui.group(ui.field("subject", placeholder="Paper for the autumn"),
                             ui.field("supplier_ids", widget="many2many_tags",
                                      readonly="state not in ('draft', 'asked')"),
                             ui.custom_fields(), name="main"),
                    ui.group(ui.field("answer_until", readonly=closed),
                             ui.field("user_id", widget="many2one_avatar"),
                             ui.field("team_id"), ui.field("company_id", readonly=closed),
                             name="who"),
                ),
                ui.field("comparison", widget="comparison", nolabel=True,
                         invisible="not comparison"),
                ui.notebook(
                    ui.page("What is needed", ui.field("line_ids", ui.list(
                        ui.field("sequence", widget="handle"),
                        ui.field("product_id", domain="[('can_buy', '=', True)]"),
                        ui.field("description"), ui.field("quantity"), ui.field("unit_id"),
                        editable="bottom",
                    ), nolabel=True, readonly=closed), name="lines"),
                    ui.page("Text", ui.group(ui.field("intro", readonly=closed), name="text"),
                            name="text"),
                ),
            ),
            ui.chatter(),
        )  # fmt: skip

    @view(id="request_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name", filter_domain="['|', ('name', 'ilike', self), "
                                           "('subject', 'ilike', self)]"),
            ui.field("supplier_ids"), ui.field("user_id"), ui.field("team_id"),
            ui.field("line_ids", string="Product",
                     filter_domain="[('line_ids.product_id.name', 'ilike', self)]"),
            ui.filter("mine", "Mine", domain="[('user_id', '=', uid)]"),
            ui.separator(),
            ui.filter("open", "Open", domain=[("state", "in", ["draft", "asked"])]),
            ui.filter("done", "Ordered", domain=[("state", "=", "done")]),
            ui.group_by("state"), ui.group_by("user_id"),
        )  # fmt: skip


class PurchasingRequestLine(models.Model):
    _name = "purchasing.request.line"
    _description = "Line of a purchase request"
    _order = "sequence, id"

    request_id = fields.Many2one("purchasing.request", string="Request", required=True, index=True,
                                 ondelete="cascade")  # fmt: skip
    sequence = fields.Integer(default=10)
    product_id = fields.Many2one("catalog.product", string="Product", ondelete="restrict",
                                 index=True)  # fmt: skip
    description = fields.Text()
    quantity = fields.Float(default=1.0, digits=(16, 6))
    unit_id = fields.Many2one("catalog.unit", string="Unit", ondelete="restrict")

    _quantity_positive = models.Constraint("quantity > 0", "Ask for more than nothing.")

    def _compute_display_name(self) -> None:
        for line in self:
            line.display_name = line._short()

    @api.private
    def _short(self) -> str:
        return self.product_id.sudo().name or (self.description or "").split("\n")[0][:200]

    @api.private
    def _as_asked(self) -> dict[str, Any]:
        """The values of the line of an order for this one."""
        return {
            "request_line_id": self.id, "product_id": self.product_id.id or False,
            "description": self.description or False, "quantity": self.quantity,
            "unit_id": self.unit_id.id or self.product_id.sudo().unit_id.id or False,
            "sequence": self.sequence,
        }  # fmt: skip

    @api.onchange("product_id")
    def _onchange_product(self) -> None:
        self.unit_id = self.product_id.sudo().unit_id

    @api.constrains("product_id", "description")
    def _check_what(self) -> None:
        for line in self:
            if not line.product_id and not (line.description or "").strip():
                raise UserError(_("Choose a product, or describe what you need."))

    def create(self, vals_list: Any) -> Any:
        lines = super().create(vals_list)
        lines.mapped("request_id")._check_draft()
        for line in lines.filtered(lambda line: line.product_id and not line.unit_id):
            line.unit_id = line.product_id.sudo().unit_id
        return lines

    def write(self, vals: Any) -> bool:
        self.mapped("request_id")._check_draft()
        return super().write(vals)

    def unlink(self) -> bool:
        """The suppliers are not asked for it any more either."""
        self.check_access("unlink")
        self.mapped("request_id")._check_draft()
        lines = self.env["purchasing.order.line"].sudo().search([
            ("request_line_id", "in", self.ids), ("order_id.state", "in", list(OPEN)),
        ])  # fmt: skip
        lines.unlink()
        return super().unlink()
