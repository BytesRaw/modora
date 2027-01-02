# SPDX-License-Identifier: Apache-2.0
"""The chart of accounts of a company."""

from __future__ import annotations

from datetime import date
from typing import Any

from modora import _, ui, view
from modora.exceptions import UserError
from modora.orm import api, fields, models
from modora.tools import amounts

KINDS = [
    ("bank", "Bank and cash"), ("receivable", "Owed by customers"),
    ("current_asset", "Other current assets"), ("fixed_asset", "Fixed assets"),
    ("payable", "Owed to suppliers"), ("current_debt", "Other short-term debts"),
    ("long_debt", "Long-term debts"), ("equity", "Equity"),
    ("income", "Sales"), ("other_income", "Other income"),
    ("cost", "Cost of what was sold"), ("expense", "Running costs"),
    ("depreciation", "Depreciation"),
]  # fmt: skip
OWED = ("receivable", "payable")
"""Kinds whose lines are somebody's, and open until they are settled."""
MONETARY = ("bank", "receivable", "payable", "current_debt", "long_debt")
"""Kinds that are money, and worth another amount when a rate changes."""
NATURES = [("asset", "Assets"), ("liability", "Liabilities"), ("equity", "Equity"),
           ("income", "Income"), ("expense", "Expenses")]  # fmt: skip
NATURE_OF = {
    "bank": "asset", "receivable": "asset", "current_asset": "asset", "fixed_asset": "asset",
    "payable": "liability", "current_debt": "liability", "long_debt": "liability",
    "equity": "equity", "income": "income", "other_income": "income",
    "cost": "expense", "expense": "expense", "depreciation": "expense",
}  # fmt: skip


class AccountingAccount(models.Model):
    _name = "accounting.account"
    _description = "Account"
    _order = "code, id"
    _search_fields = ("code", "name")
    _custom_fields = True
    _audit = True

    code = fields.Char(required=True, size=32, help="Sorts the accounts, e.g. 1200.")
    name = fields.Char(required=True)
    kind = fields.Selection(KINDS, string="Kind", required=True, default="expense",
                            help="Where the account stands in the reports.")  # fmt: skip
    nature = fields.Selection(NATURES, compute="_compute_nature", store=True)
    open_items = fields.Boolean(
        string="Lines are settled", compute="_compute_open_items", store=True, readonly=False,
        help="Each line stays open until others settle it, like invoices and their payments.",
    )  # fmt: skip
    company_id = fields.Many2one("org.company", string="Company", required=True, index=True,
                                 default=lambda self: self.env.company.id or False,
                                 ondelete="restrict")  # fmt: skip
    currency_id = fields.Many2one(related="company_id.currency_id", string="Currency")
    note = fields.Text(string="What it is for")
    active = fields.Boolean(default=True)
    balance = fields.Monetary(compute="_compute_balance",
                              help="Debit less credit of the posted entries.")  # fmt: skip

    _code_unique = models.UniqueIndex("company_id", "code",
                                      message="The company has an account with this code.")  # fmt: skip

    @api.depends("code", "name")
    def _compute_display_name(self) -> None:
        for account in self:
            account.display_name = f"{account.code or ''} {account.name or ''}".strip()

    @api.private
    def _search_display_name(self, operator: str, value: Any) -> list[Any]:
        return self._found(operator, value)

    @api.private
    def _found(self, operator: str, text: Any) -> list[Any]:
        """By how the code begins, by the name, or by both as they are shown."""
        if operator not in ("ilike", "like", "=") or not isinstance(text, str):
            return [("name", operator, text)]
        code, _space, name = text.strip().partition(" ")
        both = ["&", ("code", "=", code), ("name", operator, name.strip())]
        begins = ("code", "=", text) if operator == "=" else ("code", "=ilike", f"{text.strip()}%")
        return ["|", "|", begins, ("name", operator, text), *both] if name else [
            "|", begins, ("name", operator, text)
        ]  # fmt: skip

    @api.model
    @api.readonly
    def name_search(
        self, name: str = "", domain: Any = None, operator: str = "ilike", limit: int | None = 100
    ) -> list[list[Any]]:
        """By code or by name."""
        found = [*self._found(operator, name), *(domain or [])] if name else list(domain or [])
        rows = self.search_read(found, ["display_name"], limit=limit)
        return [[row["id"], row["display_name"]] for row in rows]

    @api.depends("kind")
    def _compute_nature(self) -> None:
        for account in self:
            account.nature = NATURE_OF.get(account.kind or "", False)

    @api.depends("kind")
    def _compute_open_items(self) -> None:
        for account in self:
            account.open_items = account.kind in OWED

    def _compute_balance(self) -> None:
        found = {row["account_id"]: row for row in self._sums()}
        for account in self:
            row = found.get(account.id)
            account.balance = amounts.add([row["debit"], -row["credit"]]) if row else 0.0

    @api.private
    def _sums(self, begin: date | None = None, end: date | None = None) -> list[dict[str, Any]]:
        """``{"account_id", "debit", "credit"}`` of the posted lines of these accounts, in one
        query, for who may read them."""
        domain: list[Any] = [("account_id", "in", self.ids), ("state", "=", "posted")]
        domain += [("date", ">=", begin)] if begin else []
        domain += [("date", "<=", end)] if end else []
        rows = self.env["accounting.entry.line"].read_group(
            domain, ["account_id"], ["debit:sum", "credit:sum"]
        )
        return [
            {"account_id": row["account_id"], "debit": row["debit:sum"] or 0.0,
             "credit": row["credit:sum"] or 0.0}
            for row in rows
        ]  # fmt: skip

    @api.model
    @api.tool()
    @api.readonly
    def balances(self, begin: str = "", end: str = "") -> list[dict[str, Any]]:
        """What the accounts of the company come to, from the day ``begin`` to the day ``end``
        (YYYY-MM-DD, both may be left out): debit, credit and their difference of the posted
        entries. Income and debts are negative. To look up figures of the books."""
        self.check_access("read")
        accounts = self.with_context(active_test=False).search(
            [("company_id", "=", self.env.company.id)]
        )
        sums = accounts._sums(date.fromisoformat(begin) if begin else None,
                              date.fromisoformat(end) if end else None)  # fmt: skip
        found = {row["account_id"]: row for row in sums}
        return [
            {"code": account.code, "name": account.name, "nature": account.nature,
             "debit": row["debit"], "credit": row["credit"],
             "balance": amounts.add([row["debit"], -row["credit"]]),
             "currency": self.env.company.currency_id.name}
            for account in accounts if (row := found.get(account.id))
        ]  # fmt: skip

    def write(self, vals: Any) -> bool:
        self.check_access("write")
        if "company_id" in vals:
            moved = self.filtered(lambda account: account.company_id.id != vals["company_id"])
            lines = self.env["accounting.entry.line"].sudo()
            if moved and lines.search([("account_id", "in", moved.ids)], limit=1):
                raise UserError(_("Entries use this account: it stays with its company."))
        return super().write(vals)

    @view(id="account_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("code"), ui.field("name"), ui.field("kind"),
            ui.field("nature", optional="hide"), ui.field("balance"),
            ui.field("company_id", optional="hide"), ui.custom_fields(),
        )  # fmt: skip

    @view(id="account_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(
            ui.stat_buttons(ui.stat_button(
                "accounting.action_account_lines", type="action", string="Lines", icon="list",
                counts=True,
            )),
            ui.group(
                ui.group(ui.field("code", placeholder="1200"),
                         ui.field("name", placeholder="Bank"), ui.field("kind"),
                         ui.field("open_items"), name="main"),
                ui.group(ui.field("balance"), ui.field("company_id"), ui.field("active"),
                         ui.custom_fields(), name="details"),
            ),
            ui.field("note"),
        ))  # fmt: skip

    @view(id="account_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name", string="Account",
                     filter_domain="['|', ('code', '=ilike', self + '%'), "
                                   "('name', 'ilike', self)]"),
            ui.field("kind"), ui.custom_fields(),
            *(ui.filter(nature, label, domain=[("nature", "=", nature)])
              for nature, label in NATURES),
            ui.separator(),
            ui.filter("archived", "Archived", domain=[("active", "=", False)]),
            ui.group_by("nature"), ui.group_by("kind"),
        )  # fmt: skip
