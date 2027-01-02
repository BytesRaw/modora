# SPDX-License-Identifier: Apache-2.0
"""Projects, departments, cost centres: whose the amounts of a line are (ARCHITECTURE §5.14).

They are no part of what is sealed: whose a cost is may be found out later, and is corrected
without a second entry. The audit log says who did.
"""

from __future__ import annotations

from typing import Any

from modora import _, ui, view
from modora.exceptions import UserError, ValidationError
from modora.orm import api, fields, models
from modora.tools import amounts

from .entry import STATES

NEEDS = [("free", "May be given"), ("result", "Needed on income and costs")]


TOGETHER = object()
"""In the context of a line that writes its shares: it checks them at the end. An object, so that
nobody can say it over the API."""


class AccountingDimension(models.Model):
    _name = "accounting.dimension"
    _description = "Dimension"
    _order = "sequence, id"

    name = fields.Char(required=True, translate=True, help="One of them, e.g. Project.")
    need = fields.Selection(NEEDS, string="On a line", required=True, default="free")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("org.company", string="Company", required=True, index=True,
                                 default=lambda self: self.env.company.id or False,
                                 ondelete="restrict")  # fmt: skip
    value_ids = fields.One2many("accounting.dimension.value", "dimension_id", string="Values")

    def write(self, vals: Any) -> bool:
        self.check_access("write")
        if "company_id" in vals and self.sudo().filtered(
            lambda one: one.value_ids and one.company_id.id != vals["company_id"]
        ):
            raise UserError(_("A dimension with values stays with its company."))
        return super().write(vals)

    @view(id="dimension_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("sequence", widget="handle"), ui.field("name"), ui.field("need"),
            ui.field("company_id", optional="hide"),
        )  # fmt: skip

    @view(id="dimension_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(
            ui.group(
                ui.group(ui.field("name", placeholder="Project"), ui.field("need"), name="main"),
                ui.group(ui.field("company_id", readonly="id and value_ids"), ui.field("active"),
                         name="details"),
            ),
            ui.field("value_ids", ui.list(
                ui.field("code"), ui.field("name"), ui.field("active", widget="boolean"),
                editable="bottom",
            )),
        ))  # fmt: skip


class AccountingDimensionValue(models.Model):
    _name = "accounting.dimension.value"
    _description = "Value of a dimension"
    _order = "dimension_id, code, name, id"
    _search_fields = ("code", "name")

    dimension_id = fields.Many2one("accounting.dimension", string="Dimension", required=True,
                                   index=True, ondelete="cascade")  # fmt: skip
    code = fields.Char(size=32)
    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(related="dimension_id.company_id", store=True, string="Company")

    _code_unique = models.UniqueIndex("dimension_id", "code",
                                      message="Another value has this code.")  # fmt: skip

    def write(self, vals: Any) -> bool:
        self.check_access("write")
        if "dimension_id" in vals:
            moved = self.sudo().filtered(lambda one: one.dimension_id.id != vals["dimension_id"])
            shares = self.env["accounting.dimension.share"].sudo()
            if moved and shares.search([("value_id", "in", moved.ids)], limit=1):
                raise UserError(_("Lines are shared out to this value: it stays where it is."))
        return super().write(vals)


class AccountingDimensionShare(models.Model):
    _name = "accounting.dimension.share"
    _description = "Share of a line"
    _order = "date desc, line_id desc, id"
    _rec_name = "value_id"
    _audit = True

    line_id = fields.Many2one("accounting.entry.line", string="Line", required=True, index=True,
                              ondelete="cascade")  # fmt: skip
    value_id = fields.Many2one("accounting.dimension.value", string="Project or department",
                               required=True, index=True, ondelete="restrict",
                               domain="[('company_id', '=', company_id)]")  # fmt: skip
    dimension_id = fields.Many2one(related="value_id.dimension_id", store=True, index=True,
                                   string="Dimension")  # fmt: skip
    percent = fields.Float(digits=(5, 2), required=True, default=100.0)
    amount = fields.Monetary(compute="_compute_amount", store=True,
                             help="Debit less credit.")  # fmt: skip
    currency_id = fields.Many2one(
        related="line_id.entry_id.company_id.currency_id", string="Currency"
    )

    # ------------------------------------------------------------ what it repeats of its line
    date = fields.Date(related="line_id.date", store=True)
    state = fields.Selection(STATES, related="line_id.state", store=True, string="Status")
    account_id = fields.Many2one(related="line_id.account_id", store=True, string="Account")
    contact_id = fields.Many2one(related="line_id.contact_id", store=True, string="Contact")
    company_id = fields.Many2one(related="line_id.company_id", store=True, string="Company")
    entry_id = fields.Many2one(related="line_id.entry_id", string="Entry")
    what = fields.Char(related="line_id.what", string="What for")

    _in_percent = models.Constraint("percent > 0 AND percent <= 100",
                                    "A share is above 0 and up to 100 %.")  # fmt: skip
    _once = models.UniqueIndex("line_id", "value_id",
                               message="A line is shared out to a value once.")  # fmt: skip
    _posted_idx = models.Index("dimension_id", "value_id", "date", "account_id", "amount",
                               where="state = 'posted'")  # fmt: skip

    @api.constrains("line_id", "value_id")
    def _check_company(self) -> None:
        for share in self.sudo():
            if share.value_id.company_id != share.line_id.entry_id.company_id:
                raise ValidationError(_("{record} belongs to another company.",
                                        record=share.value_id.display_name))  # fmt: skip

    # A share of a posted line that is written by itself: the line is still shared out whole.
    @api.private
    def _check_lines(self, lines: Any) -> None:
        if self.env.context.get("shares") is not TOGETHER:
            lines.sudo().exists().filtered(lambda line: line.state == "posted")._check_shares()

    def create(self, vals_list: Any) -> Any:
        shares = super().create(vals_list)
        shares._check_lines(shares.mapped("line_id"))
        return shares

    def write(self, vals: Any) -> bool:
        before = self.mapped("line_id")
        done = super().write(vals)
        if not vals.keys().isdisjoint(("line_id", "value_id", "percent")):
            self._check_lines(before | self.mapped("line_id"))
        return done

    def unlink(self) -> bool:
        lines = self.mapped("line_id")
        done = super().unlink()
        self._check_lines(lines)
        return done

    @api.depends("percent", "dimension_id", "line_id.balance", "line_id.share_ids.percent")
    def _compute_amount(self) -> None:
        for line in self.mapped("line_id"):
            by_dimension: dict[int, Any] = {}
            for share in line.share_ids:
                key = share.dimension_id.id
                by_dimension[key] = by_dimension.get(key, share.browse()) | share
            for shares in by_dimension.values():
                percents = [share.percent or 0.0 for share in shares]
                rest = max(amounts.add([100, *(-x for x in percents)]), 0.0)
                step = line.company_id.currency_id._step()
                parts = amounts.split(line.balance or 0.0, [*percents, rest], step)
                for share, part in zip(shares, parts, strict=False):
                    share.amount = part
        for share in self - self.mapped("line_id.share_ids"):
            share.amount = 0.0

    @api.depends("value_id", "percent")
    def _compute_display_name(self) -> None:
        for share in self:
            share.display_name = f"{share.value_id.display_name or ''} {share.percent:g} %".strip()

    # ------------------------------------------------------------ views
    @view(id="share_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("date"), ui.field("dimension_id"), ui.field("value_id"),
            ui.field("account_id"), ui.field("entry_id"), ui.field("percent"),
            ui.field("amount", sum="Together"), ui.field("what"),
            ui.field("contact_id", optional="hide"), ui.field("company_id", optional="hide"),
            create=False, delete=False,
        )  # fmt: skip

    @view(id="share_pivot", type="pivot")
    def _view_pivot(self) -> Any:
        return ui.pivot(ui.field("value_id"), ui.field("account_id"),
                        ui.field("amount", role="measure"))  # fmt: skip

    @view(id="share_graph", type="graph")
    def _view_graph(self) -> Any:
        return ui.graph(ui.field("value_id"), ui.field("amount", role="measure"))

    @view(id="share_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("value_id"), ui.field("dimension_id"), ui.field("account_id"),
            ui.field("contact_id"), ui.field("date"),
            ui.filter("posted", "Posted", domain=[("state", "=", "posted")]),
            ui.separator(),
            ui.filter("income", "Income", domain=[("account_id.nature", "=", "income")]),
            ui.filter("costs", "Costs", domain=[("account_id.nature", "=", "expense")]),
            ui.group_by("dimension_id"), ui.group_by("value_id"), ui.group_by("account_id"),
            ui.group_by("date"),
        )  # fmt: skip
