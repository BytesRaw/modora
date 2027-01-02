# SPDX-License-Identifier: Apache-2.0
"""*Settle*: see what open lines settle of each other before it is booked."""

from __future__ import annotations

from typing import Any

from modora import _, ui, view
from modora.exceptions import UserError
from modora.orm import Command, api, fields, models
from modora.tools import amounts

RESTS = [("open", "Stays open"), ("exchange", "Is an exchange difference")]


class AccountingSettle(models.TransientModel):
    _name = "accounting.settle"
    _description = "Settle open lines"

    line_ids = fields.Many2many("accounting.entry.line", string="Lines", required=True)
    rest = fields.Selection(
        RESTS, string="What is left over", required=True, default="open",
        help="Choose the exchange when everything was paid, but at another rate than that of "
             "the day.",
    )  # fmt: skip
    foreign = fields.Boolean(compute="_compute_preview")
    preview = fields.Text(string="What happens", compute="_compute_preview")

    def default_get(self, fields_list: Any) -> dict[str, Any]:
        values = super().default_get(fields_list)
        lines = self.env["accounting.entry.line"].browse(self.env.context.get("active_ids") or [])
        if lines and "line_ids" in fields_list:
            lines.check_access("read")
            values["line_ids"] = [Command.set(lines.ids)]
        return values

    def _compute_display_name(self) -> None:
        for wizard in self:
            wizard.display_name = _("Settle")

    @api.private
    def _lines(self) -> Any:
        self.ensure_one()
        return self.env["accounting.entry.line"].browse(self.line_ids.ids)

    @api.depends("line_ids", "rest")
    def _compute_preview(self) -> None:
        for wizard in self:
            lines = wizard._lines()
            lines.check_access("read")
            wizard.foreign = bool(lines.sudo().mapped("foreign_currency_id"))
            if not lines:
                wizard.preview = ""
                continue
            matches, full = self.env["accounting.match"].sudo(), wizard.rest == "exchange"
            try:
                parts = matches._plan([lines.sudo()], full and wizard.foreign)[0]
            except UserError as error:
                wizard.preview = str(error)
                continue
            taken, text = {part.id: part for part in parts}, []
            for line in lines.sudo():
                part, other = taken.get(line.id), line.foreign_currency_id
                open_ = line.open_foreign if other else line.open_amount
                own = part.own if part else 0.0
                left = amounts.add([open_, -own])
                show = (other or line.currency_id).format
                text.append(
                    _("{entry}: {amount} settled, {left} stays open", entry=line.entry_id.number,
                      amount=show(own), left=show(left)) if left
                    else _("{entry}: {amount} settled", entry=line.entry_id.number,
                           amount=show(own))
                )  # fmt: skip
            rest = amounts.add(part.home for part in parts)
            if rest:
                amount = lines[0].currency_id.format(abs(rest))
                text.append(_("Loss of the exchange: {amount}", amount=amount) if rest > 0
                            else _("Gain of the exchange: {amount}", amount=amount))  # fmt: skip
            wizard.preview = "\n".join(text)

    def action_settle(self) -> dict[str, Any]:
        """Let the lines settle each other, and show the match."""
        self.ensure_one()
        lines = self._lines()
        if not lines:
            raise UserError(_("Choose the lines that settle each other."))
        lines.check_access("write")
        full = self.rest == "exchange"
        if full and not lines.sudo().mapped("foreign_currency_id"):
            raise UserError(_("All of this is in the currency of the company: what is left over "
                              "is no exchange difference."))  # fmt: skip
        match = self.env["accounting.match"]._make([lines], full=full)
        action = self.env["sys.action"].load_action("accounting.action_matches")
        return {**action, "views": ["form"], "res_id": match.id}

    @view(id="settle_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("action_settle", string="Settle", class_="md-primary")),
            ui.sheet(
                ui.field("preview", readonly=True, nolabel=True),
                ui.group(ui.field("line_ids", widget="many2many_tags", invisible=True),
                         ui.field("foreign", invisible=True),
                         ui.field("rest", invisible="not foreign"), name="main"),
            ),
            string="Settle", create=False, delete=False,
        )  # fmt: skip
