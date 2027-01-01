# SPDX-License-Identifier: Apache-2.0
"""The lines of an entry: an account, and debit or credit.

A line repeats the day, the state, the journal and the company of its entry, so that balances
over years read one table.
"""

from __future__ import annotations

from typing import Any

from modora import ui, view
from modora.orm import api, fields, models
from modora.tools import amounts

from . import chain
from .entry import STATES, refuse_merge

_STATE_OF = "(SELECT state FROM accounting_entry WHERE id = {row}.entry_id)"
_DIFFERS = (
    "NEW.{name} IS DISTINCT FROM (SELECT {name} FROM accounting_entry WHERE id = NEW.entry_id)"
)
_OTHER = " OR ".join(_DIFFERS.format(name=name) for name in chain.COPIES)
_MESSAGE = "The lines of a posted entry do not change. Reverse the entry instead."


class AccountingEntryLine(models.Model):
    _name = "accounting.entry.line"
    _description = "Line of an entry"
    _order = "date desc, entry_id desc, sequence, id"
    _rec_name = "text"
    _custom_fields = True

    entry_id = fields.Many2one("accounting.entry", string="Entry", required=True, index=True,
                               ondelete="cascade")  # fmt: skip
    sequence = fields.Integer(default=10)
    account_id = fields.Many2one("accounting.account", string="Account", required=True,
                                 ondelete="restrict", same_company=True,
                                 domain="[('company_id', '=', company_id)]")  # fmt: skip
    contact_id = fields.Many2one("contact.contact", string="Contact", ondelete="restrict",
                                 index=True)  # fmt: skip
    text = fields.Char()
    what = fields.Char(string="What for", compute="_compute_what",
                       help="The text of the line, or else that of the entry.")  # fmt: skip
    debit = fields.Monetary()
    credit = fields.Monetary()
    balance = fields.Monetary(compute="_compute_balance", store=True, precompute=True,
                              help="Debit less credit.")  # fmt: skip
    currency_id = fields.Many2one(related="entry_id.company_id.currency_id", string="Currency")

    # ------------------------------------------------------------ what it repeats of its entry
    date = fields.Date(related="entry_id.date", store=True)
    state = fields.Selection(STATES, related="entry_id.state", store=True, string="Status")
    journal_id = fields.Many2one(related="entry_id.journal_id", store=True, string="Journal")
    company_id = fields.Many2one(related="entry_id.company_id", store=True, string="Company")

    _one_side = models.Constraint(
        "debit >= 0 AND credit >= 0 AND (debit = 0 OR credit = 0)",
        "A line has a debit or a credit, above zero. For the opposite use the other side.",
    )
    # what accounts come to in a period is read from this index alone
    _posted_idx = models.Index("account_id", "date", "company_id", "debit", "credit", "balance",
                               where="state = 'posted'")  # fmt: skip

    _no_more = models.Guard("insert", f"{_STATE_OF.format(row='NEW')} = 'posted'", _MESSAGE)
    _final = models.Guard(
        "update",
        f"({_STATE_OF.format(row='OLD')} = 'posted'"
        f" AND ({{changed:entry_id,balance,{','.join(chain.LINE)}}} OR {_OTHER}))"
        f" OR (NEW.entry_id IS DISTINCT FROM OLD.entry_id"
        f" AND {_STATE_OF.format(row='NEW')} = 'posted')",
        _MESSAGE,
    )
    _kept = models.Guard("delete", f"{_STATE_OF.format(row='OLD')} = 'posted'", _MESSAGE)

    @api.depends("debit", "credit")
    def _compute_balance(self) -> None:
        for line in self:
            line.balance = amounts.add([line.debit or 0.0, -(line.credit or 0.0)])

    @api.depends("text", "entry_id.memo")
    def _compute_what(self) -> None:
        for line in self:
            line.what = line.text or line.entry_id.memo

    @api.depends("text", "account_id")
    def _compute_display_name(self) -> None:
        for line in self:
            line.display_name = line.text or line.account_id.sudo().display_name or ""

    # ------------------------------------------------------------ typing
    @api.onchange("account_id")
    def _onchange_account(self) -> None:
        """A new line proposes what is missing to balance the entry."""
        if self.debit or self.credit or not self.account_id:
            return
        missing = -amounts.add((self.entry_id.line_ids - self).mapped("balance"))
        if missing > 0:
            self.debit = missing
        elif missing < 0:
            self.credit = -missing

    @api.onchange("debit")
    def _onchange_debit(self) -> None:
        if self.debit:
            self.credit = 0.0

    @api.onchange("credit")
    def _onchange_credit(self) -> None:
        if self.credit:
            self.debit = 0.0

    # ------------------------------------------------------------ writing
    def create(self, vals_list: Any) -> Any:
        entries = self.env["accounting.entry"].browse(
            dict.fromkeys(int(vals["entry_id"]) for vals in vals_list if vals.get("entry_id"))
        )
        entries.exists()._check_draft()
        return super().create([
            {name: value for name, value in vals.items() if name not in (*chain.COPIES, "balance")}
            for vals in vals_list
        ])  # fmt: skip

    def write(self, vals: Any) -> bool:
        self.check_access("write")
        vals = {name: value for name, value in vals.items()
                if name not in (*chain.COPIES, "balance")}  # fmt: skip
        if not vals.keys().isdisjoint(("entry_id", *chain.LINE)):
            self.sudo().mapped("entry_id")._check_draft()
            if vals.get("entry_id"):
                self.env["accounting.entry"].browse(int(vals["entry_id"])).exists()._check_draft()
        return super().write(vals) if vals else True

    def unlink(self) -> bool:
        self.check_access("unlink")
        self.sudo().mapped("entry_id")._check_draft()
        return super().unlink()

    @api.private
    def _merge_prepare(
        self, model_name: str, field_name: str, target_id: int, source_ids: list[int]
    ) -> None:
        super()._merge_prepare(model_name, field_name, target_id, source_ids)
        if field_name in chain.LINE:
            refuse_merge(self, field_name, source_ids)
        elif field_name == "entry_id":
            target = self.env["accounting.entry"].sudo().browse([target_id, *source_ids])
            target._check_draft()

    def action_open_entry(self) -> dict[str, Any]:
        """Open the entry of this line."""
        self.ensure_one()
        action = self.env["sys.action"].load_action("accounting.action_entries")
        return {**action, "views": ["form"], "res_id": self.entry_id.id}

    # ------------------------------------------------------------ views
    @view(id="line_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("date"), ui.field("entry_id"), ui.field("journal_id", optional="hide"),
            ui.field("account_id"), ui.field("contact_id"),
            ui.field("debit", sum="Debit"), ui.field("credit", sum="Credit"), ui.field("what"),
            ui.field("balance", sum="Balance", optional="hide"),
            ui.field("state", widget="badge", optional="hide"),
            ui.field("company_id", optional="hide"), ui.custom_fields(),
            create=False, delete=False,
        )  # fmt: skip

    @view(id="line_form", type="form")
    def _view_form(self) -> Any:
        fields_of = lambda *names: [ui.field(name, readonly=True) for name in names]  # noqa: E731
        return ui.form(
            ui.header(ui.button("action_open_entry", string="Open the entry", class_="md-primary"),
                      ui.field("state", widget="statusbar")),
            ui.sheet(ui.group(
                ui.group(*fields_of("entry_id", "account_id", "contact_id", "what"), name="what"),
                ui.group(*fields_of("date", "journal_id", "debit", "credit"), name="amounts"),
            )),
            create=False, edit=False, delete=False,
        )  # fmt: skip

    @view(id="line_pivot", type="pivot")
    def _view_pivot(self) -> Any:
        return ui.pivot(ui.field("account_id"), ui.field("debit", role="measure"),
                        ui.field("credit", role="measure"),
                        ui.field("balance", role="measure"))  # fmt: skip

    @view(id="line_graph", type="graph")
    def _view_graph(self) -> Any:
        return ui.graph(ui.field("date", interval="month"), ui.field("balance", role="measure"))

    @view(id="line_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("text", string="Number or text",
                     filter_domain="['|', '|', ('text', 'ilike', self), "
                                   "('entry_id.memo', 'ilike', self), "
                                   "('entry_id.number', 'ilike', self)]"),
            ui.field("account_id", filter_domain="['|', ('account_id.code', '=ilike', self + '%'), "
                                                 "('account_id.name', 'ilike', self)]"),
            ui.field("contact_id"), ui.field("journal_id"), ui.field("date"), ui.field("debit"),
            ui.field("credit"), ui.custom_fields(),
            ui.filter("posted", "Posted", domain=[("state", "=", "posted")]),
            ui.filter("drafts", "Drafts", domain=[("state", "=", "draft")]),
            ui.separator(),
            ui.filter("balance_sheet", "Balance sheet",
                      domain=[("account_id.nature", "in", ["asset", "liability", "equity"])]),
            ui.filter("profit_and_loss", "Profit and loss",
                      domain=[("account_id.nature", "in", ["income", "expense"])]),
            ui.group_by("account_id"), ui.group_by("contact_id"), ui.group_by("journal_id"),
            ui.group_by("date"),
        )  # fmt: skip
