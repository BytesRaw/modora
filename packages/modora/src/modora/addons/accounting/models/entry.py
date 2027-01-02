# SPDX-License-Identifier: Apache-2.0
"""Entries: what was booked, on which day, in which journal (ARCHITECTURE §5.14).

An entry is ``draft`` until it is posted, and final from then on. Posting gives it its number
and its place in the chain of its journal (:mod:`.chain`). Three things keep it as it is: the
methods here, which say why; the guards, by which the database refuses changes from elsewhere;
and the chain, which shows those of somebody who took the guards away.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from typing import Any

import sqlalchemy as sa

from modora import _, ui, view
from modora.exceptions import UserError
from modora.orm import Command, api, fields, models
from modora.tools import amounts

from . import chain
from .account import OWED
from .rates import Rates

STATES = [("draft", "Draft"), ("posted", "Posted")]
BY_POSTING = (
    "state", "number", "position", "fiscal_year", "number_in_year", "hash", "posted_by",
    "posted_on", "reverses_id",
)  # fmt: skip
"""What only posting and reversing write."""
SEALED = tuple(name for name in chain.ENTRY if name not in BY_POSTING)
"""What people write in a draft, and nobody afterwards."""
_ALL = ",".join(("state", "hash", *chain.ENTRY))


def fiscal_year(day: date, first_month: int) -> str:
    """The name of the fiscal year of ``day``: ``2027``, or ``2027-28`` when it does not begin
    in January."""
    year = day.year if day.month >= first_month else day.year - 1
    return str(year) if first_month == 1 else f"{year}-{(year + 1) % 100:02d}"


class AccountingEntry(models.Model):
    _name = "accounting.entry"
    _inherit = "mail.thread"
    _description = "Entry"
    _order = "date desc, id desc"
    _rec_name = "number"
    _search_fields = ("number", "reference", "memo")
    _custom_fields = True

    number = fields.Char(readonly=True, copy=False, help="Given when the entry is posted.")
    state = fields.Selection(STATES, string="Status", default="draft", required=True, index=True,
                             readonly=True, copy=False)  # fmt: skip
    date = fields.Date(required=True, default=fields.Date.today, copy=False)
    journal_id = fields.Many2one(
        "accounting.journal", string="Journal", required=True, ondelete="restrict",
        same_company=True, domain="[('company_id', '=', company_id)]",
        default=lambda self: self._default_journal(),
    )  # fmt: skip
    company_id = fields.Many2one("org.company", string="Company", required=True,
                                 default=lambda self: self.env.company.id or False,
                                 ondelete="restrict")  # fmt: skip
    currency_id = fields.Many2one(related="company_id.currency_id", string="Currency")
    contact_id = fields.Many2one("contact.contact", string="Contact", ondelete="restrict",
                                 index=True)  # fmt: skip
    reference = fields.Char(copy=False, help="The number on the paper it is about.")
    memo = fields.Char(string="What for")
    line_ids = fields.One2many("accounting.entry.line", "entry_id", string="Lines", copy=True)
    amount = fields.Monetary(compute="_compute_amount", store=True,
                             help="What the debits come to.")  # fmt: skip
    difference = fields.Monetary(compute="_compute_amount", store=True,
                                 help="Debit less credit. An entry is posted when it is "
                                      "zero.")  # fmt: skip

    fiscal_year = fields.Char(string="Fiscal year", readonly=True, copy=False)
    number_in_year = fields.Integer(readonly=True, copy=False)
    position = fields.Integer(string="Place in the chain", readonly=True, copy=False)
    hash = fields.Char(readonly=True, copy=False,
                       help="Of what was booked and of the entry before it in the "
                            "journal.")  # fmt: skip
    posted_by = fields.Many2one("auth.user", string="Posted by", readonly=True, copy=False,
                                ondelete="restrict")  # fmt: skip
    posted_on = fields.Datetime(string="Posted on", readonly=True, copy=False)
    reverses_id = fields.Many2one("accounting.entry", string="Takes back", readonly=True,
                                  copy=False, ondelete="restrict")  # fmt: skip
    reversed_by_ids = fields.One2many("accounting.entry", "reverses_id", string="Taken back by",
                                      readonly=True, copy=False)  # fmt: skip

    match_ids = fields.One2many("accounting.match", "entry_id", string="Difference of",
                                readonly=True, copy=False)  # fmt: skip
    match_count = fields.Integer(compute="_compute_match_count")
    uses_currencies = fields.Boolean(compute="_compute_uses")
    uses_dimensions = fields.Boolean(compute="_compute_uses")

    _number_unique = models.UniqueIndex("company_id", "number",
                                        message="Another entry has this number.")  # fmt: skip
    _year_unique = models.UniqueIndex("journal_id", "fiscal_year", "number_in_year",
                                      message="Another entry has this number.",
                                      where="state = 'posted'")  # fmt: skip
    _position_unique = models.UniqueIndex("journal_id", "position", where="state = 'posted'",
                                          message="Another entry has this place.")  # fmt: skip
    _reversed_once = models.UniqueIndex("reverses_id",
                                        message="An entry is reversed once.")  # fmt: skip
    _date_id_idx = models.Index("date", "id")  # the list order: read, never sorted

    _begins_as_draft = models.Guard(
        "insert", "NEW.state IS DISTINCT FROM 'draft'",
        "An entry begins as a draft, and is posted afterwards.",
    )  # fmt: skip
    _balanced = models.Guard(  # 0.00005: half the smallest step of a currency; SQLite adds floats
        "update",
        "OLD.state IS DISTINCT FROM 'posted' AND NEW.state IS DISTINCT FROM 'draft' AND"
        " (NEW.state IS DISTINCT FROM 'posted' OR NEW.number IS NULL OR NEW.hash IS NULL"
        " OR NEW.position IS NULL OR"
        " (SELECT COUNT(*) = 0 OR ABS(SUM(debit) - SUM(credit)) >= 0.00005"
        " FROM accounting_entry_line WHERE entry_id = NEW.id))",
        "An entry is posted with a number, and with lines whose debit and credit are equal.",
    )  # fmt: skip
    _final = models.Guard("update", f"OLD.state = 'posted' AND {{changed:{_ALL}}}",
                          "A posted entry does not change. Reverse it instead.")  # fmt: skip
    _kept = models.Guard("delete", "OLD.state = 'posted'",
                         "A posted entry is not deleted. Reverse it instead.")  # fmt: skip

    @api.private
    def _default_journal(self) -> Any:
        journals = self.env["accounting.journal"]
        found = journals.search(
            [("company_id", "=", self.env.company.id), ("kind", "=", "general")], limit=1
        )
        return found.id or False

    @api.depends("line_ids.debit", "line_ids.credit")
    def _compute_amount(self) -> None:
        for entry in self:
            debits = entry.line_ids.mapped("debit")
            entry.amount = amounts.add(debits)
            entry.difference = amounts.add(
                [*debits, *(-x for x in entry.line_ids.mapped("credit"))]
            )

    @api.depends("match_ids", "line_ids.part_ids.match_id")
    def _compute_match_count(self) -> None:
        for entry in self:
            entry.match_count = len(entry.match_ids | entry.line_ids.mapped("part_ids.match_id"))

    @api.depends("company_id", "line_ids.foreign_currency_id")
    def _compute_uses(self) -> None:
        """Which columns the lines have: those of what the company works with."""
        several = self.env.user.has_group("locale.group_multi_currency")
        dimensions = self.env["accounting.dimension"].sudo().search(
            [("company_id", "in", self.mapped("company_id").ids)]
        )  # fmt: skip
        sharing = set(dimensions.mapped("company_id").ids)
        for entry in self:
            entry.uses_currencies = several or bool(entry.line_ids.mapped("foreign_currency_id"))
            entry.uses_dimensions = entry.company_id.id in sharing

    @api.depends("number", "reference", "memo")
    def _compute_display_name(self) -> None:
        for entry in self:
            what = entry.reference or entry.memo
            entry.display_name = entry.number or (
                _("Draft: {what}", what=what) if what else _("Draft")
            )

    # ------------------------------------------------------------ writing
    @api.private
    def _check_draft(self) -> None:
        self.check_access("read")  # the message names the entry
        posted = self.sudo().filtered(lambda entry: entry.state == "posted")[:1]
        if posted:
            raise UserError(_("{entry} is posted and does not change. Reverse it, and make a "
                              "new one.", entry=posted.number))  # fmt: skip

    def create(self, vals_list: Any) -> Any:
        """Entries begin as drafts, whatever a file or a program says."""
        for vals in vals_list:
            if vals.get("state", "draft") != "draft":
                raise UserError(_("An entry begins as a draft. Post it afterwards."))
            if given := [name for name in BY_POSTING[1:] if vals.get(name)]:
                raise UserError(_("“{field}” is filled when an entry is posted.",
                                  field=self._fields[given[0]].string))  # fmt: skip
        fresh = {**dict.fromkeys(BY_POSTING, False), "state": "draft"}
        return super().create([{**vals, **fresh} for vals in vals_list])

    def write(self, vals: Any) -> bool:
        self.check_access("write")
        vals = dict(vals)
        for name in vals.keys() & set(BY_POSTING):
            field = self._fields[name]
            given = field.convert_to_cache(vals[name], self)
            if any(field.convert_to_cache(entry[name], self) != given for entry in self.sudo()):
                raise UserError(_("An entry is posted and reversed with its buttons."))
            del vals[name]
        if not vals.keys().isdisjoint(SEALED):
            self._check_draft()
        return super().write(vals)

    def unlink(self) -> bool:
        self._check_draft()  # says more than the access rule, which hides the button
        return super().unlink()

    @api.private
    def _merge_prepare(
        self, model_name: str, field_name: str, target_id: int, source_ids: list[int]
    ) -> None:
        super()._merge_prepare(model_name, field_name, target_id, source_ids)
        if field_name in chain.ENTRY:
            refuse_merge(self, field_name, source_ids)

    @api.onchange("company_id")
    def _onchange_company(self) -> None:
        if self.journal_id.company_id != self.company_id:
            self.journal_id = self.with_company(self.company_id)._default_journal()

    @api.onchange("date")
    def _onchange_date(self) -> None:
        """Lines in another currency follow the rate of the new day."""
        foreign = self.line_ids.filtered(lambda x: x.foreign_currency_id and x.foreign_amount)
        if self.date and foreign:
            company = self.company_id or self.env.company
            rates = Rates(company, foreign.mapped("foreign_currency_id").ids, self.date)
            for line in foreign:
                line._at_rate(company, self.date, rates)

    # ------------------------------------------------------------ posting
    @api.batch_action("Post", icon="check", sequence=1,
                      confirm="Post these entries? They cannot be changed afterwards.")  # fmt: skip
    def action_post(self) -> bool:
        """Make drafts final and number them."""
        self.check_access("write")
        self._check_draft()
        self._post()
        return True

    @api.private
    def _post(self, by_itself: bool = False) -> None:
        """Post these drafts, by date, in a constant number of statements. Who calls it has
        checked that the user may. ``by_itself``: nobody typed them, so nobody is asked for a
        project or department."""
        entries = self.sudo().sorted(lambda entry: (entry.date, entry.id))
        if not entries:
            return
        entries._check_complete()
        if not by_itself:
            entries.mapped("line_ids")._check_shares()
        whose = entries.mapped("line_ids").filtered(
            lambda line: not line.contact_id and line.entry_id.contact_id
        )  # the lines are what a person's ledger is read from
        whose._write_each([{"contact_id": line.entry_id.contact_id.id} for line in whose])
        self.env.flush_all()
        journals = entries.mapped("journal_id")._take_turns()
        years = {
            entry.id: fiscal_year(entry.date, int(entry.company_id.fiscal_month or "1"))
            for entry in entries
        }
        numbers = entries._last_numbers(set(years.values()))
        ends = {journal.id: (journal.last_position, journal.last_hash) for journal in journals}
        lines = chain.lines_of(self.env, entries.ids)
        now, values = fields.Datetime.now(), []
        for entry in entries:
            journal, year = entry.journal_id, years[entry.id]
            number = numbers[journal.id, year] = numbers.get((journal.id, year), 0) + 1
            position, before = ends[journal.id]
            given: dict[str, Any] = {
                "number": f"{journal.code}/{year}/{number:05d}", "position": position + 1,
                "fiscal_year": year, "number_in_year": number, "posted_by": self.env.uid,
                "posted_on": now,
            }  # fmt: skip
            row = {
                "id": entry.id, "date": entry.date, "journal_id": journal.id,
                "company_id": entry.company_id.id, "contact_id": entry.contact_id.id,
                "reference": entry.reference, "memo": entry.memo,
                "reverses_id": entry.reverses_id.id, **given,
            }  # fmt: skip
            given["hash"] = chain.digest(before, row, lines[entry.id])
            ends[journal.id] = (position + 1, given["hash"])
            values.append({**given, "state": "posted"})
        entries._write_each(values)
        journals._write_each([
            {"last_position": ends[journal.id][0], "last_hash": ends[journal.id][1]}
            for journal in journals
        ])  # fmt: skip
        self.env.flush_all()
        entries._posted()

    @api.private
    def _posted(self) -> None:
        """These entries have just been posted: the place for what other modules do then."""

    @api.private
    def _check_complete(self) -> None:
        """Say what is missing before the database would."""
        for entry in self:
            name = entry.display_name
            if not entry.line_ids:
                raise UserError(_("{entry} has no lines.", entry=name))
            if entry.difference:
                raise UserError(_(
                    "{entry} does not balance: debit and credit differ by {amount}.",
                    entry=name, amount=entry.currency_id.format(abs(entry.difference)),
                ))  # fmt: skip
            if not entry.journal_id.active:
                raise UserError(_("The journal {journal} is archived.",
                                  journal=entry.journal_id.name))  # fmt: skip
        for line in self.mapped("line_ids"):  # what is owed is known by person
            if line.account_id.kind in OWED and not (line.contact_id or line.entry_id.contact_id):
                raise UserError(_("{account}: say whose it is, on the line or for the whole "
                                  "entry.", account=line.account_id.display_name))  # fmt: skip
        for account in self.mapped("line_ids.account_id"):
            if not account.active:
                raise UserError(_("The account {account} is archived.",
                                  account=account.display_name))  # fmt: skip

    @api.private
    def _last_numbers(self, years: Iterable[str]) -> dict[tuple[int, str], int]:
        """The last number given in each journal of these entries and fiscal year."""
        table = self._sa_table
        stmt = (
            sa.select(table.c.journal_id, table.c.fiscal_year, sa.func.max(table.c.number_in_year))
            .where(table.c.journal_id.in_(self.mapped("journal_id").ids),
                   table.c.fiscal_year.in_(sorted(years)), table.c.state == "posted")
            .group_by(table.c.journal_id, table.c.fiscal_year)
        )  # fmt: skip
        rows: Any = self.env.cr.execute(stmt).all()
        return {(journal, year): last for journal, year, last in rows}

    # ------------------------------------------------------------ reversing
    @api.batch_action("Reverse", icon="undo", sequence=2)
    def action_reverse(self) -> dict[str, Any]:
        """Take entries back with opposite ones."""
        self.check_access("write")
        self._check_reversible()
        action = self.env["sys.action"].load_action("accounting.action_reverse")
        return {**action, "context": {"active_ids": self.ids}}

    @api.private
    def _check_reversible(self) -> None:
        for entry in self.sudo():
            if entry.state != "posted":
                raise UserError(_("{entry} is a draft: change or delete it.",
                                  entry=entry.display_name))  # fmt: skip
            if entry.reversed_by_ids:
                raise UserError(_("{entry} is reversed already, by {other}.", entry=entry.number,
                                  other=entry.reversed_by_ids[0].display_name))  # fmt: skip
            if entry.match_ids or entry.line_ids.mapped("part_ids"):
                raise UserError(_("Lines of {entry} are settled. Undo that first, with the button "
                                  "Settled.", entry=entry.number))  # fmt: skip

    @api.private
    def _reverse(self, day: date | None, reason: str = "") -> Any:
        """Post the opposite of each of these entries on ``day``, or on its own; returns what was
        posted. Open lines and their opposites settle each other."""
        self.check_access("write")
        self._check_reversible()
        early = self.filtered(lambda entry: day is not None and entry.date > day)[:1]
        if early:
            raise UserError(_("{entry} is of {date}: it cannot be taken back before.",
                              entry=early.number, date=early.date))  # fmt: skip
        reversals = self.create([
            {"date": day or entry.date, "journal_id": entry.journal_id.id, "company_id": entry.company_id.id,
             "contact_id": entry.contact_id.id, "reference": entry.reference,
             "memo": ": ".join(part for part in (
                 _("Reversal of {entry}", entry=entry.number), reason.strip()) if part),
             "line_ids": [Command.create({
                 "account_id": line.account_id.id, "contact_id": line.contact_id.id,
                 "text": line.text, "debit": line.credit, "credit": line.debit,
                 "sequence": line.sequence, "foreign_currency_id": line.foreign_currency_id.id,
                 "foreign_amount": -(line.foreign_amount or 0.0),
                 "share_ids": [Command.create({"value_id": share.value_id.id,
                                               "percent": share.percent})
                               for share in line.share_ids],
             }) for line in entry.line_ids]}
            for entry in self
        ])  # fmt: skip
        reversals.sudo()._write_each([{"reverses_id": entry.id} for entry in self])
        reversals._post(by_itself=True)
        groups: dict[Any, Any] = {}
        for line in (self | reversals).mapped("line_ids").filtered("is_open"):
            first = line.entry_id.reverses_id or line.entry_id
            key = (first.id, line.account_id.id, line.contact_id.id)
            groups[key] = groups.get(key, line) | line
        self.env["accounting.match"]._make([g for g in groups.values() if len(g) > 1], full=True)
        return reversals

    @api.private
    def _settle_with(self, *others: Any) -> Any:
        """Let the open lines of these entries and ``others`` settle each other, account by
        account and contact by contact: for a module that knows what a payment is for."""
        entries = self.browse([*self.ids, *(one if isinstance(one, int) else one.id
                                            for one in others)])  # fmt: skip
        groups: dict[Any, Any] = {}
        for line in entries.sudo().mapped("line_ids").filtered("is_open"):
            key = (line.account_id.id, line.contact_id.id)
            groups[key] = groups.get(key, line.browse()) | line
        return self.env["accounting.match"]._make([
            lines for lines in groups.values()
            if len({(line.open_foreign or line.open_amount) > 0 for line in lines}) > 1
        ])  # fmt: skip

    def action_open_matches(self) -> dict[str, Any]:
        """What settled the lines of this entry, or what it is the difference of."""
        self.ensure_one()
        action = self.env["sys.action"].load_action("accounting.action_matches")
        found = self.match_ids | self.line_ids.mapped("part_ids.match_id")
        return {**action, "domain": [("id", "in", found.ids)], "context": {}}

    # ------------------------------------------------------------ views
    @view(id="entry_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("date"), ui.field("number"), ui.field("contact_id"),
            ui.field("amount", sum="Total"), ui.field("state", widget="badge"), ui.field("memo"),
            ui.field("journal_id", optional="hide"), ui.field("reference", optional="hide"),
            ui.field("difference", optional="hide"), ui.field("posted_by", optional="hide"),
            ui.field("company_id", optional="hide"), ui.custom_fields(),
        )  # fmt: skip

    @view(id="entry_form", type="form")
    def _view_form(self) -> Any:
        final = "state == 'posted'"
        return ui.form(
            ui.header(
                ui.button("action_post", string="Post", class_="md-primary",
                          invisible="state == 'posted' or not id",
                          confirm="Post this entry? It cannot be changed afterwards."),
                ui.button("action_reverse", string="Reverse",
                          invisible="state != 'posted' or reversed_by_ids"),
                ui.field("state", widget="statusbar"),
            ),
            ui.sheet(
                ui.stat_buttons(ui.stat_button(
                    "action_open_matches", string="Settled", count="match_count",
                    icon="link", invisible="not match_count",
                )),
                ui.group(
                    ui.group(
                        ui.field("number", invisible="not number"),
                        ui.field("memo", readonly=final, placeholder="Office rent for May"),
                        ui.field("contact_id", readonly=final, widget="many2one_avatar",
                                 options={"image": "image"}),
                        ui.field("reference", readonly=final),
                        ui.custom_fields(), name="main",
                    ),
                    ui.group(
                        ui.field("date", readonly=final), ui.field("journal_id", readonly=final),
                        ui.field("company_id", readonly=final),
                        ui.field("reverses_id", invisible="not reverses_id"),
                        ui.field("reversed_by_ids", widget="many2many_tags", readonly=True,
                                 invisible="not reversed_by_ids"),
                        ui.field("uses_currencies", invisible=True),
                        ui.field("uses_dimensions", invisible=True), name="where",
                    ),
                ),
                ui.notebook(
                    ui.page("Lines",
                        ui.field("line_ids", ui.list(
                            ui.field("sequence", widget="handle"),
                            ui.field("account_id"), ui.field("contact_id", optional="show"),
                            ui.field("text"),
                            ui.field("foreign_amount",
                                     column_invisible="not parent.uses_currencies"),
                            ui.field("foreign_currency_id",
                                     column_invisible="not parent.uses_currencies"),
                            ui.field("debit", sum="Debit"), ui.field("credit", sum="Credit"),
                            ui.field("value_ids", string="Projects", widget="many2many_tags",
                                     column_invisible="not parent.uses_dimensions"),
                            ui.custom_fields(),
                            editable="bottom",
                        ), readonly=final, nolabel=True),
                        ui.group(ui.group(name="room"),
                                 ui.group(ui.field("amount"),
                                          ui.field("difference", invisible="not difference"),
                                          name="totals")),
                        name="lines"),
                    ui.page("Proof",
                        ui.group(
                            ui.group(ui.field("posted_by", widget="many2one_avatar"),
                                     ui.field("posted_on"), name="posted"),
                            ui.group(ui.field("position"), ui.field("hash"), name="chain"),
                        ),
                        name="proof", invisible="state != 'posted'"),
                ),
            ),
            ui.chatter(),
        )  # fmt: skip

    @view(id="entry_pivot", type="pivot")
    def _view_pivot(self) -> Any:
        return ui.pivot(ui.field("journal_id"), ui.field("date", interval="month", role="column"),
                        ui.field("amount", role="measure"))  # fmt: skip

    @view(id="entry_graph", type="graph")
    def _view_graph(self) -> Any:
        return ui.graph(ui.field("date", interval="month"), ui.field("journal_id"),
                        ui.field("amount", role="measure"))  # fmt: skip

    @view(id="entry_dashboard", type="dashboard")
    def _view_dashboard(self) -> Any:
        posted = [("state", "=", "posted")]
        lines: dict[str, Any] = {"model": "accounting.entry.line"}
        return ui.dashboard(
            ui.kpi("Drafts to post", name="drafts", domain=[("state", "=", "draft")],
                   action="accounting.action_entries"),
            ui.kpi("Posted this month", name="posted", domain=posted, date="date",
                   action="accounting.action_entries"),
            ui.tile("Bank and cash",
                    ui.pivot(ui.field("account_id"), ui.field("balance", role="measure")),
                    domain=[*posted, ("account_id.kind", "=", "bank")], name="bank", width=2,
                    **lines),
            ui.tile("Customers owe",
                    ui.pivot(ui.field("contact_id"), ui.field("open_amount", role="measure"),
                             default_order="open_amount desc", limit=6),
                    domain=[("is_open", "=", True), ("account_id.kind", "=", "receivable")],
                    width=2, name="customers", **lines),
            ui.tile("Owed to suppliers",
                    ui.pivot(ui.field("contact_id"), ui.field("open_amount", role="measure"),
                             default_order="open_amount", limit=6),
                    domain=[("is_open", "=", True), ("account_id.kind", "=", "payable")],
                    width=2, name="suppliers", **lines),
            ui.tile("Entries by month",
                    ui.graph(ui.field("date"), ui.field("amount", role="measure")),
                    domain=posted, date="date", last="12 months", width=2, name="by_month"),
            ui.tile("Costs of the last 12 months",
                    ui.pivot(ui.field("account_id"), ui.field("balance", role="measure"),
                             default_order="balance desc", limit=6),
                    domain=[*posted, ("account_id.nature", "=", "expense")], date="date",
                    last="12 months", width=2, name="costs", **lines),
            ui.tile("Drafts",
                    ui.list(ui.field("date"), ui.field("journal_id"), ui.field("memo"),
                            ui.field("amount"), limit=5, default_order="date, id"),
                    domain=[("state", "=", "draft")], width=2, name="waiting"),
        )  # fmt: skip

    @view(id="entry_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("number", string="Number, reference or text",
                     filter_domain="['|', '|', ('number', 'ilike', self), "
                                   "('reference', 'ilike', self), ('memo', 'ilike', self)]"),
            ui.field("contact_id"), ui.field("journal_id"), ui.field("date"), ui.field("amount"),
            ui.field("line_ids", string="Account",
                     filter_domain="['|', ('line_ids.account_id.code', '=ilike', self + '%'), "
                                   "('line_ids.account_id.name', 'ilike', self)]"),
            ui.custom_fields(),
            ui.filter("drafts", "Drafts", domain=[("state", "=", "draft")]),
            ui.filter("posted", "Posted", domain=[("state", "=", "posted")]),
            ui.filter("unbalanced", "Do not balance", domain=[("difference", "!=", 0)]),
            ui.separator(),
            ui.filter("reversals", "Reversals", domain=[("reverses_id", "!=", False)]),
            ui.filter("reversed", "Reversed", domain=[("reversed_by_ids", "!=", False)]),
            ui.group_by("journal_id"), ui.group_by("state"), ui.group_by("date"),
            ui.group_by("contact_id"), ui.group_by("fiscal_year"),
        )  # fmt: skip


def refuse_merge(model: Any, field_name: str, source_ids: list[int]) -> None:
    """Records that posted entries or lines of ``model`` name in ``field_name`` are not merged
    into others: that would change what was booked."""
    found = model.sudo().search(
        [(field_name, "in", source_ids), ("state", "=", "posted")], limit=1, order="id"
    )
    if found:
        raise UserError(_("Posted entries name {record}, and they do not change. Archive it "
                          "instead of merging it into another, or keep it and merge the other "
                          "way round.", record=found[field_name].display_name))  # fmt: skip
