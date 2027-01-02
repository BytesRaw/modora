# SPDX-License-Identifier: Apache-2.0
"""Matches: which lines settle each other, and what the exchange made of it
(ARCHITECTURE §5.14).

A match takes a part of two or more lines of one account. The parts add up to nothing in the
currency of the company: what a changed rate left over is booked by an entry of its own, whose
line is one of the parts. So a line is settled when its parts are all of it, and its parts say
why something is open.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from modora import _, ui, view
from modora.exceptions import UserError
from modora.orm import Command, api, fields, models
from modora.tools import amounts

from .rates import Rates
from .settling import Item, Part, settle


class AccountingMatch(models.Model):
    _name = "accounting.match"
    _description = "Settled lines"
    _order = "date desc, id desc"

    date = fields.Date(required=True, readonly=True, index=True,
                       help="The day of the last line: from then on they are settled.")  # fmt: skip
    account_id = fields.Many2one("accounting.account", string="Account", required=True,
                                 readonly=True, ondelete="restrict")  # fmt: skip
    contact_id = fields.Many2one("contact.contact", string="Contact", readonly=True, index=True,
                                 ondelete="restrict")  # fmt: skip
    company_id = fields.Many2one("org.company", string="Company", required=True, readonly=True,
                                 ondelete="restrict")  # fmt: skip
    currency_id = fields.Many2one(related="company_id.currency_id", string="Currency")
    part_ids = fields.One2many("accounting.match.part", "match_id", string="Parts", readonly=True)
    amount = fields.Monetary(compute="_compute_amount", store=True,
                             help="What was settled, as the debits say.")  # fmt: skip
    entry_id = fields.Many2one("accounting.entry", string="Exchange difference", readonly=True,
                               index=True, ondelete="restrict",
                               help="What the rates made of it between the days.")  # fmt: skip

    @api.depends("part_ids.amount")
    def _compute_amount(self) -> None:
        for match in self:
            match.amount = amounts.add(
                part.amount for part in match.part_ids if (part.amount or 0.0) > 0
            )

    @api.depends("account_id", "contact_id")
    def _compute_display_name(self) -> None:
        for match in self:
            match.display_name = match.contact_id.sudo().display_name or (
                match.account_id.sudo().display_name or ""
            )

    # ------------------------------------------------------------ settling
    @api.private
    def _check_group(self, lines: Any) -> None:
        """Say why these lines cannot settle each other."""
        name = lines[0].account_id.display_name
        if len(lines.mapped("account_id")) > 1 or len(lines.mapped("company_id")) > 1:
            raise UserError(_("Choose lines of one account: what is on two accounts does not "
                              "settle each other."))  # fmt: skip
        if not lines[0].account_id.open_items:
            raise UserError(_("The lines of {account} are not settled. Its form has a switch "
                              "for that.", account=name))  # fmt: skip
        if len(lines.mapped("contact_id")) > 1 or 0 < len(lines.filtered("contact_id")) < len(
            lines
        ):
            raise UserError(_("Choose lines of one contact."))
        for line in lines:
            if line.state != "posted":
                raise UserError(_("Only posted lines settle each other. Post {entry} first.",
                                  entry=line.entry_id.display_name))  # fmt: skip
            if not line.is_open:
                raise UserError(_("A line of {entry} is settled already.",
                                  entry=line.entry_id.number))  # fmt: skip

    @api.private
    def _plan(self, groups: Sequence[Any], full: bool = False) -> list[list[Part]]:
        """What each of ``groups``, lines of one account, takes of its lines."""
        found: list[list[Part]] = []
        known: dict[Any, Rates] = {}
        foreign: dict[Any, tuple[set[int], Any]] = {}
        for lines in groups:
            self._check_group(lines)
            ids, last = foreign.get(lines[0].company_id, (set(), lines[0].date))
            ids |= {line.foreign_currency_id.id for line in lines if line.foreign_currency_id}
            foreign[lines[0].company_id] = (ids, max(last, *lines.mapped("date")))
        for company, (ids, last) in foreign.items():
            known[company] = Rates(company, ids, last)
        for lines in groups:
            rates = known[lines[0].company_id]
            items = [
                Item(line.id, line.date, line.open_amount,
                     line.open_foreign if line.foreign_currency_id else line.open_amount,
                     line.foreign_currency_id.id or rates.home.id)
                for line in lines
            ]  # fmt: skip
            sides = {item.own > 0 for item in items if item.own} or {
                item.home > 0 for item in items
            }
            parts = settle(items, rates.home.id, rates, full) if len(sides) > 1 else []
            if len(parts) < 2:
                raise UserError(_("Choose a debit and a credit: lines of one side do not settle "
                                  "each other."))  # fmt: skip
            found.append(parts)
        return found

    @api.private
    def _make(self, groups: Sequence[Any], full: bool = False) -> Any:
        """Let the lines of each of ``groups`` settle each other, the oldest first, in a constant
        number of statements. With ``full`` all of them are settled, and what is left over is a
        difference of the exchange. Who calls it has checked that the user may."""
        matches = self.sudo()
        if not groups:
            return matches.browse()
        groups = [lines.sudo() for lines in groups]
        plan = matches._plan(groups, full)
        left = [amounts.add(part.home for part in parts) for parts in plan]
        booked = matches._book([
            (lines, rest) for lines, rest in zip(groups, left, strict=True) if rest
        ])  # fmt: skip
        entries = iter(booked)
        rows = []
        for lines, parts, rest in zip(groups, plan, left, strict=True):
            by_id = {line.id: line for line in lines}
            entry = next(entries) if rest else None
            values = [
                {"line_id": part.id, "amount": part.home,
                 "foreign_amount": part.own if by_id[part.id].foreign_currency_id else 0.0}
                for part in parts
            ]  # fmt: skip
            if entry:
                own = entry.line_ids.filtered(lambda x, a=lines[0].account_id: x.account_id == a)
                values.append({"line_id": own.id, "amount": -rest, "foreign_amount": 0.0})
            rows.append({
                "date": max(by_id[part.id].date for part in parts),
                "account_id": lines[0].account_id.id, "contact_id": lines[0].contact_id.id,
                "company_id": lines[0].company_id.id, "entry_id": entry.id if entry else False,
                "part_ids": [Command.create(value) for value in values],
            })  # fmt: skip
        return matches.create(rows)

    @api.private
    def _book(self, differences: Sequence[tuple[Any, float]]) -> Any:
        """Post what the exchange made of each group of lines: a loss above zero, a gain below."""
        entries = []
        where = {company: company._exchange_accounts()
                 for company in {lines[0].company_id for lines, _rest in differences}}  # fmt: skip
        for lines, rest in differences:
            company = lines[0].company_id
            used = where[company]
            currencies = lines.mapped("foreign_currency_id")
            currency = currencies.id if len(currencies) == 1 else False
            entries.append({
                "date": max(lines.mapped("date")), "journal_id": used["journal"].id,
                "company_id": company.id, "contact_id": lines[0].contact_id.id,
                "memo": _("Exchange difference"),
                "line_ids": [
                    Command.create({
                        "account_id": lines[0].account_id.id, "sequence": 10,
                        "contact_id": lines[0].contact_id.id, "foreign_currency_id": currency,
                        "debit": max(-rest, 0.0), "credit": max(rest, 0.0)}),
                    Command.create({
                        "account_id": used["loss" if rest > 0 else "gain"].id, "sequence": 20,
                        "debit": max(rest, 0.0), "credit": max(-rest, 0.0)}),
                ],
            })  # fmt: skip
        booked = self.env["accounting.entry"].sudo().create(entries)
        booked._post(by_itself=True)
        return booked

    def action_undo(self) -> dict[str, Any]:
        """Open the lines again, and take back the difference that was booked. Shows the lines:
        the match itself is gone."""
        self.check_access("read")
        self.env["accounting.entry"].check_access("write")
        matches: Any = self.sudo()
        entries = matches.mapped("entry_id")
        lines = matches.mapped("part_ids.line_id").filtered(lambda x: x.entry_id not in entries)
        parts: Any = matches.mapped("part_ids")
        parts.unlink()  # not left to the database: the lines are open again
        matches._forget()
        if entries:
            entries._reverse(None, _("The lines are open again"))
        action = self.env["sys.action"].load_action("accounting.action_open_lines")
        return {**action, "target": "main", "domain": [("id", "in", lines.ids)]}

    @api.private
    def _forget(self) -> None:
        super().unlink()

    def unlink(self) -> bool:
        """A match is not just forgotten: what it booked is taken back."""
        self.check_access("unlink")
        self.action_undo()
        return True

    # ------------------------------------------------------------ views
    @view(id="match_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("date"), ui.field("contact_id"), ui.field("account_id"),
            ui.field("amount", sum="Settled"), ui.field("entry_id"),
            ui.field("company_id", optional="hide"), create=False, delete=False,
        )  # fmt: skip

    @view(id="match_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button(
                "action_undo", string="Undo",
                confirm="Open these lines again? An exchange difference is taken back.",
            )),
            ui.sheet(
                ui.group(
                    ui.group(ui.field("contact_id", invisible="not contact_id"),
                             ui.field("account_id"), ui.field("date"), name="what"),
                    ui.group(ui.field("amount"),
                             ui.field("entry_id", invisible="not entry_id"), name="result"),
                ),
                ui.field("part_ids", ui.list(
                    ui.field("date"), ui.field("entry_id"), ui.field("amount", sum="Together"),
                    ui.field("foreign_amount"), ui.field("foreign_currency_id"),
                    create=False, delete=False,
                ), nolabel=True),
            ),
            create=False, edit=False, delete=False,
        )  # fmt: skip

    @view(id="match_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("contact_id"), ui.field("account_id"), ui.field("date"),
            ui.filter("exchange", "With an exchange difference",
                      domain=[("entry_id", "!=", False)]),
            ui.group_by("contact_id"), ui.group_by("account_id"), ui.group_by("date"),
        )  # fmt: skip


class AccountingMatchPart(models.Model):
    _name = "accounting.match.part"
    _description = "Settled part of a line"
    _order = "date, id"
    _rec_name = "entry_id"

    match_id = fields.Many2one("accounting.match", string="Match", required=True, index=True,
                               readonly=True, ondelete="cascade")  # fmt: skip
    line_id = fields.Many2one("accounting.entry.line", string="Line", required=True, index=True,
                              readonly=True, ondelete="restrict")  # fmt: skip
    amount = fields.Monetary(readonly=True, help="Of a debit above zero, of a credit below.")
    foreign_amount = fields.Monetary(string="In its currency", readonly=True,
                                     currency_field="foreign_currency_id")  # fmt: skip
    currency_id = fields.Many2one(related="match_id.company_id.currency_id", string="Currency")
    foreign_currency_id = fields.Many2one(related="line_id.foreign_currency_id")
    company_id = fields.Many2one(related="match_id.company_id", store=True, string="Company")
    date = fields.Date(related="line_id.date", store=True, string="Day of the line")
    settled_on = fields.Date(related="match_id.date", store=True, string="Settled on")
    entry_id = fields.Many2one(related="line_id.entry_id", string="Entry")

    _once = models.UniqueIndex("match_id", "line_id", message="A match takes a line once.")
