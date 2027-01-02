# SPDX-License-Identifier: Apache-2.0
"""*Value at the rate of a day*: what is open in other currencies at the end of a period."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import sqlalchemy as sa

from modora import _, ui, view
from modora.exceptions import UserError
from modora.orm import Command, api, fields, models
from modora.tools import amounts

from .account import MONETARY
from .rates import Rates

type Row = tuple[int, int | None, int, float, float, float]
"""Account, contact, currency, the amount in it, what the books say, and what it is worth."""


class AccountingValuation(models.TransientModel):
    _name = "accounting.valuation"
    _description = "Value at the rate of a day"

    date = fields.Date(string="At the end of", required=True,
                       default=lambda self: self._last_month_end())  # fmt: skip
    company_id = fields.Many2one("org.company", string="Company", required=True,
                                 default=lambda self: self.env.company.id or False)  # fmt: skip
    preview = fields.Text(string="What is booked", compute="_compute_preview")

    def _last_month_end(self) -> date:
        return fields.Date.today(self).replace(day=1) - timedelta(days=1)

    def _compute_display_name(self) -> None:
        for wizard in self:
            wizard.display_name = _("Value at the rate of a day")

    @api.depends("date", "company_id")
    def _compute_preview(self) -> None:
        for wizard in self:
            if not (wizard.date and wizard.company_id):
                wizard.preview = ""
                continue
            try:
                rows = wizard._rows()
            except UserError as error:  # a rate is missing: the day can be changed
                wizard.preview = str(error)
                continue
            accounts = self.env["accounting.account"].browse([row[0] for row in rows])
            contacts = self.env["contact.contact"].browse([row[1] for row in rows if row[1]])
            named = {one.id: one.display_name for one in accounts}
            known = {one.id: one.name for one in contacts}
            home = wizard.company_id.currency_id
            lines = []
            for account, contact, currency, own, booked, worth in rows:
                who, what = known.get(contact), named[account]
                lines.append(_(
                    "{what}: {own} is {worth}, and {booked} in the books",
                    what=f"{what}, {who}" if who else what,
                    own=self.env["locale.currency"].browse(currency).format(own),
                    worth=home.format(worth), booked=home.format(booked),
                ))  # fmt: skip
            wizard.preview = "\n".join(lines) or _("Everything is worth what the books say.")

    @api.private
    def _rows(self) -> list[Row]:
        """What is open in other currencies at the end of the day and is worth another amount
        then, in two queries and the rates."""
        self.ensure_one()
        self.env["accounting.entry"].check_access("read")
        if self.company_id not in self.env.companies:
            raise UserError(_("Choose a company you work for."))
        self.env.flush_all()
        lines = self.env["accounting.entry.line"]._sa_table
        parts = self.env["accounting.match.part"]._sa_table
        accounts = self.env["accounting.account"]._sa_table
        keys = (lines.c.account_id, sa.case((accounts.c.open_items, lines.c.contact_id)),
                lines.c.foreign_currency_id)  # fmt: skip
        keys = (keys[0], keys[1].label("whose"), keys[2])
        where = (lines.c.company_id == self.company_id.id, lines.c.state == "posted",
                 lines.c.date <= self.date, lines.c.foreign_currency_id.is_not(None),
                 accounts.c.kind.in_(MONETARY))  # fmt: skip
        joined = lines.join(accounts, accounts.c.id == lines.c.account_id)
        found: dict[tuple[int, int | None, int], list[list[float]]] = {}
        booked = (
            sa.select(*keys, sa.func.sum(lines.c.foreign_amount), sa.func.sum(lines.c.balance))
            .select_from(joined).where(*where).group_by(*keys)
        )  # fmt: skip
        settled = (
            sa.select(*keys, -sa.func.sum(parts.c.foreign_amount), -sa.func.sum(parts.c.amount))
            .select_from(joined.join(parts, parts.c.line_id == lines.c.id))
            .where(*where, parts.c.settled_on <= self.date).group_by(*keys)
        )  # fmt: skip
        for stmt in (booked, settled):
            for row in self.env.cr.execute(stmt).all():
                account, contact, currency, own, home = tuple(row)
                own_sums, home_sums = found.setdefault((account, contact, currency), [[], []])
                own_sums.append(own or 0)
                home_sums.append(home or 0)
        rates = Rates(self.company_id, {key[2] for key in found}, self.date)
        rows: list[Row] = []
        for (account, contact, currency), (owns, homes) in sorted(
            found.items(), key=lambda item: (item[0][0], item[0][1] or 0, item[0][2])
        ):
            own = rates.currencies[currency].round(amounts.add(owns))
            home = rates.home.round(amounts.add(homes))
            worth = rates.convert(own, currency, rates.home.id, self.date)
            if worth != home:
                rows.append((account, contact, currency, own, home, worth))
        return rows

    def action_book(self) -> dict[str, Any]:
        """Post the differences at the end of the day, and take them back on the next."""
        self.ensure_one()
        self.check_access("write")
        self.env["accounting.entry"].check_access("write")
        rows = self._rows()
        if not rows:
            raise UserError(_("Everything is worth what the books say: there is nothing to book."))
        used = self.company_id.sudo()._exchange_accounts()
        lines, gain, loss = [], [], []
        for account, contact, currency, _own, booked, worth in rows:
            value = amounts.add([worth, -booked])
            (gain if value > 0 else loss).append(value)
            lines.append({"account_id": account, "contact_id": contact,
                          "foreign_currency_id": currency, "debit": max(value, 0.0),
                          "credit": max(-value, 0.0)})  # fmt: skip
        for name, values in (("gain", gain), ("loss", loss)):
            if values:
                total = amounts.add(values)
                lines.append({"account_id": used[name].id, "debit": max(-total, 0.0),
                              "credit": max(total, 0.0)})  # fmt: skip
        entry = self.env["accounting.entry"].sudo().create({
            "date": self.date, "journal_id": used["journal"].id,
            "company_id": self.company_id.id,
            "memo": _("Value of other currencies on {date}", date=self.date),
            "line_ids": [Command.create({**line, "sequence": 10 * i})
                         for i, line in enumerate(lines, 1)],
        })  # fmt: skip
        entry._post(by_itself=True)
        taken_back = entry._reverse(self.date + timedelta(days=1))
        action = self.env["sys.action"].load_action("accounting.action_entries")
        return {**action, "domain": [("id", "in", [entry.id, taken_back.id])], "context": {}}

    @view(id="valuation_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("action_book", string="Book it", class_="md-primary")),
            ui.sheet(
                ui.group(ui.field("date"), ui.field("company_id"), name="main"),
                ui.field("preview", readonly=True),
            ),
            string="Value at the rate of a day", create=False, delete=False,
        )  # fmt: skip
