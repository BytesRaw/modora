# SPDX-License-Identifier: Apache-2.0
"""The lines of an entry: an account, and debit or credit.

A line repeats the day, the state, the journal and the company of its entry, so that balances
over years read one table.
"""

from __future__ import annotations

from typing import Any

from modora import _, ui, view
from modora.exceptions import UserError
from modora.orm import Command, api, fields, models
from modora.tools import amounts

from . import chain
from .dimension import TOGETHER
from .entry import STATES, refuse_merge
from .rates import Rates

_STATE_OF = "(SELECT state FROM accounting_entry WHERE id = {row}.entry_id)"
_DIFFERS = (
    "NEW.{name} IS DISTINCT FROM (SELECT {name} FROM accounting_entry WHERE id = NEW.entry_id)"
)
_OTHER = " OR ".join(_DIFFERS.format(name=name) for name in chain.COPIES)
BY_ITSELF = (*chain.COPIES, "balance", "open_amount", "open_foreign", "is_open", "part_ids")
"""What nobody writes: it follows from the entry and the matches."""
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

    foreign_currency_id = fields.Many2one(
        "locale.currency", string="Other currency", ondelete="restrict",
        help="When the line is not in the currency of the company.",
    )  # fmt: skip
    foreign_amount = fields.Monetary(
        string="In that currency", currency_field="foreign_currency_id",
        help="Above zero for a debit, below zero for a credit. Debit and credit follow at the "
             "rate of the day; type them when the bank took another one.",
    )  # fmt: skip

    # ------------------------------------------------------------ what it learns later
    part_ids = fields.One2many("accounting.match.part", "line_id", string="Settled",
                               readonly=True, copy=False)  # fmt: skip
    open_amount = fields.Monetary(string="Open", compute="_compute_open", store=True,
                                  help="Debit less credit that nothing settles yet.")  # fmt: skip
    open_foreign = fields.Monetary(string="Open in that currency", compute="_compute_open",
                                   store=True, currency_field="foreign_currency_id")  # fmt: skip
    is_open = fields.Boolean(compute="_compute_open", store=True)
    share_ids = fields.One2many("accounting.dimension.share", "line_id", string="Shares",
                                copy=True)  # fmt: skip
    value_ids = fields.Many2many(
        "accounting.dimension.value", string="Projects and departments",
        compute="_compute_values", inverse="_inverse_values",
        domain="[('company_id', '=', company_id)]",
        help="Several of one dimension share the line equally. Open the line for other shares.",
    )  # fmt: skip

    # ------------------------------------------------------------ what it repeats of its entry
    date = fields.Date(related="entry_id.date", store=True)
    state = fields.Selection(STATES, related="entry_id.state", store=True, string="Status")
    journal_id = fields.Many2one(related="entry_id.journal_id", store=True, string="Journal")
    company_id = fields.Many2one(related="entry_id.company_id", store=True, string="Company")

    _one_side = models.Constraint(
        "debit >= 0 AND credit >= 0 AND (debit = 0 OR credit = 0)",
        "A line has a debit or a credit, above zero. For the opposite use the other side.",
    )
    _foreign_named = models.Constraint(
        "foreign_currency_id IS NOT NULL OR foreign_amount IS NULL OR foreign_amount = 0",
        "Say which currency the amount is in.",
    )
    _foreign_side = models.Constraint(
        "foreign_amount IS NULL OR (foreign_amount >= 0 AND credit = 0)"
        " OR (foreign_amount <= 0 AND debit = 0)",
        "The amount in another currency is above zero for a debit and below zero for a credit.",
    )
    _open_idx = models.Index("account_id", "contact_id", "date", where="is_open")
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

    @api.depends("balance", "foreign_amount", "state", "account_id.open_items",
                 "part_ids.amount", "part_ids.foreign_amount")  # fmt: skip
    def _compute_open(self) -> None:
        for line in self:
            counts = line.state == "posted" and line.account_id.sudo().open_items
            parts = line.sudo().part_ids if counts else ()
            line.open_amount = amounts.add(
                [line.balance or 0.0, *(-(part.amount or 0.0) for part in parts)]
            ) if counts else 0.0  # fmt: skip
            line.open_foreign = amounts.add(
                [line.foreign_amount or 0.0, *(-(part.foreign_amount or 0.0) for part in parts)]
            ) if counts else 0.0  # fmt: skip
            line.is_open = bool(line.open_amount or line.open_foreign)

    @api.depends("share_ids.value_id")
    def _compute_values(self) -> None:
        for line in self:
            line.value_ids = line.share_ids.mapped("value_id")

    def _inverse_values(self) -> None:
        """The values chosen share the line equally, dimension by dimension. Where they are the
        same as before, the shares stay."""
        for line in self:
            wanted: dict[int, list[int]] = {}
            for value in line.value_ids:
                wanted.setdefault(value.dimension_id.id, []).append(value.id)
            given: dict[int, Any] = {}
            for share in line.share_ids:
                given[share.dimension_id.id] = given.get(share.dimension_id.id, share) | share
            commands: list[Any] = []
            for dimension in {*wanted, *given}:
                chosen, shares = wanted.get(dimension, []), given.get(dimension)
                if shares and sorted(shares.mapped("value_id").ids) == sorted(chosen):
                    continue
                commands += [Command.delete(share.id) for share in shares or ()]
                commands += [
                    Command.create({"value_id": value, "percent": percent})
                    for value, percent in zip(
                        chosen, amounts.split(100, [1] * len(chosen)), strict=True
                    )
                ]
            if commands:
                line.share_ids = commands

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

    @api.onchange("foreign_amount", "foreign_currency_id")
    def _onchange_foreign(self) -> None:
        if self.foreign_currency_id:
            self._at_rate(self.entry_id.company_id or self.env.company, self.entry_id.date)
        else:
            self.foreign_amount = 0.0

    @api.private
    def _at_rate(self, company: Any, day: Any, rates: Rates | None = None) -> None:
        """Fill debit and credit in memory from the amount in another currency."""
        if not (self.foreign_currency_id and self.foreign_amount and day):
            return
        rates = rates or Rates(company, [self.foreign_currency_id.id], day)
        value = rates.convert(self.foreign_amount, self.foreign_currency_id.id, rates.home.id, day)
        self.debit, self.credit = max(value, 0.0), max(-value, 0.0)

    # ------------------------------------------------------------ writing
    @api.private
    def _value_foreign(self, given: list[bool]) -> None:
        """Of new or changed lines in another currency: debit and credit at the rate of the day
        where they were not ``given``. The currency of the company is no other currency."""
        foreign = [(line, known) for line, known in zip(self.sudo(), given, strict=True)
                   if line.foreign_currency_id]  # fmt: skip
        by_company: dict[Any, list[Any]] = {}
        for line, known in foreign:
            by_company.setdefault(line.entry_id.company_id, []).append((line, known))
        for company, rows in by_company.items():
            todo = [(line, known) for line, known in rows
                    if not known or line.foreign_currency_id == company.currency_id]  # fmt: skip
            if not todo:
                continue
            lines = self.browse([line.id for line, _known in todo]).sudo()
            rates = Rates(company, lines.mapped("foreign_currency_id").ids,
                          max(lines.mapped("entry_id.date")))  # fmt: skip
            values = []
            for line, known in todo:
                new: dict[str, Any] = {}
                if not known:
                    worth = rates.convert(line.foreign_amount or 0.0, line.foreign_currency_id.id,
                                          rates.home.id, line.entry_id.date)  # fmt: skip
                    new = {"debit": max(worth, 0.0), "credit": max(-worth, 0.0)}
                if line.foreign_currency_id == rates.home:
                    new |= {"foreign_currency_id": False, "foreign_amount": 0.0}
                values.append({"debit": line.debit, "credit": line.credit,
                               "foreign_currency_id": line.foreign_currency_id.id,
                               "foreign_amount": line.foreign_amount, **new})  # fmt: skip
            lines._write_each(values)

    def create(self, vals_list: Any) -> Any:
        entries = self.env["accounting.entry"].browse(
            dict.fromkeys(int(vals["entry_id"]) for vals in vals_list if vals.get("entry_id"))
        )
        entries.exists()._check_draft()
        lines = super().create([
            {name: value for name, value in vals.items() if name not in BY_ITSELF}
            for vals in vals_list
        ])  # fmt: skip
        if any(vals.get("foreign_currency_id") for vals in vals_list):
            lines._value_foreign([bool(vals.get("debit") or vals.get("credit")
                                       or not vals.get("foreign_amount")) for vals in vals_list])  # fmt: skip
        return lines

    def write(self, vals: Any) -> bool:
        self.check_access("write")
        vals = {name: value for name, value in vals.items() if name not in BY_ITSELF}
        if not vals.keys().isdisjoint(("entry_id", *chain.LINE)):
            self.sudo().mapped("entry_id")._check_draft()
            if vals.get("entry_id"):
                self.env["accounting.entry"].browse(int(vals["entry_id"])).exists()._check_draft()
        sharing = not vals.keys().isdisjoint(("share_ids", "value_ids"))
        if sharing and self.env.context.get("shares") is not TOGETHER:
            done = self.with_context(shares=TOGETHER).write(vals)
            self.sudo().filtered(lambda line: line.state == "posted")._check_shares()
            return done
        given = not vals.keys().isdisjoint(("debit", "credit"))
        foreign = self.browse()
        if vals.get("foreign_amount"):
            foreign = self
        elif vals.get("foreign_currency_id") and "foreign_amount" not in vals:
            foreign = self.filtered("foreign_amount")
        if foreign and not given:  # the side may change: nothing stands there in between
            (self - foreign).write(vals)
            done = super(AccountingEntryLine, foreign).write({**vals, "debit": 0.0, "credit": 0.0})
        else:
            done = super().write(vals) if vals else True
        if foreign:
            foreign._value_foreign([given] * len(foreign))
        return done

    @api.private
    def _check_shares(self) -> None:
        """Each dimension a line is shared out in gets all of it, and where the company asks for
        one, income and costs say whose they are."""
        asked = self.env["accounting.dimension"].sudo().search(
            [("company_id", "in", self.mapped("company_id").ids), ("need", "=", "result")]
        )  # fmt: skip
        for line in self:
            shares: dict[Any, list[float]] = {}
            for share in line.share_ids:
                shares.setdefault(share.dimension_id, []).append(share.percent)
            what = line.account_id.display_name
            for dimension, percents in shares.items():
                if amounts.add(percents) != 100:
                    raise UserError(_(
                        "{account}: the shares of {dimension} are {percent} % in all. They have "
                        "to be 100 %.", account=what, dimension=dimension.name,
                        percent=f"{amounts.add(percents):g}",
                    ))  # fmt: skip
            if line.account_id.nature in ("income", "expense"):
                for dimension in asked:
                    if dimension.company_id == line.company_id and dimension not in shares:
                        raise UserError(_("{account}: choose a {dimension}.", account=what,
                                          dimension=dimension.name))  # fmt: skip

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

    @api.batch_action("Settle", icon="link", sequence=1)
    def action_settle(self) -> dict[str, Any]:
        """Let open lines of one account settle each other: see first what happens."""
        self.check_access("write")
        action = self.env["sys.action"].load_action("accounting.action_settle")
        return {**action, "context": {"active_ids": self.ids}}

    @api.model
    @api.tool()
    @api.readonly
    def open_items(self, contact: str = "", limit: int = 50) -> list[dict[str, Any]]:
        """What customers and suppliers of the company still owe or are owed, by contact,
        account and currency, the largest first: above zero they owe the company, below zero
        the company owes them. ``contact`` is a part of a name. To look up who has to pay."""
        self.check_access("read")
        domain: list[Any] = [("is_open", "=", True), ("company_id", "=", self.env.company.id)]
        if contact:
            domain.append(("contact_id", "ilike", contact))
        rows = self.read_group(
            domain, ["contact_id", "account_id", "foreign_currency_id"],
            ["open_amount:sum", "open_foreign:sum", "date:min", "__count"],
        )  # fmt: skip
        rows.sort(key=lambda row: -abs(row["open_amount:sum"] or 0))
        rows = rows[: max(1, min(limit, 200))]
        contacts = self.env["contact.contact"].browse(
            [row["contact_id"] for row in rows if row["contact_id"]]
        )  # fmt: skip
        names = {one.id: one.display_name for one in contacts}
        accounts = self.env["accounting.account"].browse([row["account_id"] for row in rows])
        codes = {one.id: one.display_name for one in accounts}
        currencies = self.env["locale.currency"].browse(
            [row["foreign_currency_id"] for row in rows if row["foreign_currency_id"]]
        )  # fmt: skip
        other = {one.id: one.name for one in currencies}
        return [
            {"contact": names.get(row["contact_id"]), "account": codes[row["account_id"]],
             "open": row["open_amount:sum"], "currency": self.env.company.currency_id.name,
             "since": str(row["date:min"]), "lines": row["__count"],
             **({"open_in": {other[row["foreign_currency_id"]]: row["open_foreign:sum"]}}
                if row["foreign_currency_id"] else {})}
            for row in rows
        ]  # fmt: skip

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
            ui.field("foreign_amount", optional="hide"),
            ui.field("foreign_currency_id", optional="hide"),
            ui.field("open_amount", sum="Open", optional="hide"),
            ui.field("open_foreign", optional="hide"),
            ui.field("state", widget="badge", optional="hide"),
            ui.field("company_id", optional="hide"), ui.custom_fields(),
            create=False, delete=False,
        )  # fmt: skip

    @view(id="open_list", type="list", priority=50)
    def _view_open_list(self) -> Any:
        return ui.list(
            ui.field("date"), ui.field("entry_id"), ui.field("contact_id"),
            ui.field("open_amount", sum="Open"),
            ui.field("open_foreign", invisible="not foreign_currency_id"),
            ui.field("foreign_currency_id"), ui.field("balance", optional="show"),
            ui.field("what"), ui.field("account_id", optional="hide"),
            ui.field("company_id", optional="hide"), ui.custom_fields(),
            create=False, delete=False,
        )  # fmt: skip

    @view(id="line_form", type="form")
    def _view_form(self) -> Any:
        fields_of = lambda *names: [ui.field(name, readonly=True) for name in names]  # noqa: E731
        return ui.form(
            ui.header(ui.button("action_open_entry", string="Open the entry", class_="md-primary"),
                      ui.field("state", widget="statusbar")),
            ui.sheet(
                ui.group(
                    ui.group(*fields_of("entry_id", "account_id", "contact_id", "what"),
                             name="what"),
                    ui.group(
                        *fields_of("date", "journal_id", "debit", "credit"),
                        ui.field("foreign_amount", readonly=True,
                                 invisible="not foreign_currency_id"),
                        ui.field("foreign_currency_id", readonly=True,
                                 invisible="not foreign_currency_id"),
                        ui.field("open_amount", invisible="not is_open"),
                        ui.field("is_open", invisible=True),
                        ui.field("open_foreign", invisible="not open_foreign"), name="amounts"),
                ),
                ui.notebook(
                    ui.page("Projects and departments", ui.field("share_ids", ui.list(
                        ui.field("company_id", column_invisible=True),
                        ui.field("value_id"), ui.field("dimension_id", readonly=True),
                        ui.field("percent"), ui.field("amount"), editable="bottom",
                    ), nolabel=True), name="shares"),
                    ui.page("Settled", ui.field("part_ids", ui.list(
                        ui.field("settled_on"), ui.field("match_id"), ui.field("amount"),
                        ui.field("foreign_amount", optional="show"),
                        ui.field("foreign_currency_id", optional="show"),
                        create=False, delete=False,
                    ), nolabel=True), name="settled", invisible="not part_ids"),
                ),
            ),
            create=False, delete=False,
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
            ui.field("text", string="Number, text or contact",
                     filter_domain="['|', '|', '|', ('text', 'ilike', self), "
                                   "('contact_id.name', 'ilike', self), "
                                   "('entry_id.memo', 'ilike', self), "
                                   "('entry_id.number', 'ilike', self)]"),
            ui.field("account_id", filter_domain="['|', ('account_id.code', '=ilike', self + '%'), "
                                                 "('account_id.name', 'ilike', self)]"),
            ui.field("contact_id"), ui.field("journal_id"), ui.field("date"), ui.field("debit"),
            ui.field("credit"), ui.custom_fields(),
            ui.filter("posted", "Posted", domain=[("state", "=", "posted")]),
            ui.filter("drafts", "Drafts", domain=[("state", "=", "draft")]),
            ui.filter("open", "Open", domain=[("is_open", "=", True)]),
            ui.filter("foreign", "In another currency",
                      domain=[("foreign_currency_id", "!=", False)]),
            ui.separator(),
            ui.filter("customers", "Customers", domain=[("account_id.kind", "=", "receivable")]),
            ui.filter("suppliers", "Suppliers", domain=[("account_id.kind", "=", "payable")]),
            ui.separator(),
            ui.filter("balance_sheet", "Balance sheet",
                      domain=[("account_id.nature", "in", ["asset", "liability", "equity"])]),
            ui.filter("profit_and_loss", "Profit and loss",
                      domain=[("account_id.nature", "in", ["income", "expense"])]),
            ui.group_by("account_id"), ui.group_by("contact_id"), ui.group_by("journal_id"),
            ui.group_by("date"), ui.group_by("foreign_currency_id"),
        )  # fmt: skip
