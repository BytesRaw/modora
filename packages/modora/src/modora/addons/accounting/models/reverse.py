# SPDX-License-Identifier: Apache-2.0
"""*Reverse*: take posted entries back, and start the right ones."""

from __future__ import annotations

from typing import Any

from modora import _, ui, view
from modora.exceptions import UserError
from modora.orm import Command, fields, models


class AccountingReverse(models.TransientModel):
    _name = "accounting.reverse"
    _description = "Reverse entries"

    entry_ids = fields.Many2many("accounting.entry", string="Entries", required=True)
    date = fields.Date(string="On", required=True, default=fields.Date.today,
                       help="The day the opposite entry is booked on.")  # fmt: skip
    reason = fields.Char(help="Stands in the text of the opposite entry.")
    correct = fields.Boolean(string="Make a draft to correct",
                             help="A copy of each entry, to change and post.")  # fmt: skip

    def default_get(self, fields_list: Any) -> dict[str, Any]:
        values = super().default_get(fields_list)
        entries = self.env["accounting.entry"].browse(self.env.context.get("active_ids") or [])
        if entries and "entry_ids" in fields_list:
            entries.check_access("read")
            values["entry_ids"] = [Command.set(entries.ids)]
        return values

    def _compute_display_name(self) -> None:
        for wizard in self:
            wizard.display_name = _("Reverse")

    def action_reverse(self) -> dict[str, Any]:
        """Post the opposite entries, and open what was made."""
        self.ensure_one()
        entries = self.entry_ids
        if not entries:
            raise UserError(_("Choose the entries to take back."))
        made = entries._reverse(self.date, self.reason or "")
        if self.correct:
            made = entries.browse([
                entry.copy({"date": entry.date, "reference": entry.reference}).id
                for entry in entries
            ])  # fmt: skip
        action = self.env["sys.action"].load_action("accounting.action_entries")
        if len(made) == 1:
            return {**action, "views": ["form"], "res_id": made.id}
        return {**action, "domain": [("id", "in", made.ids)], "context": {}}

    @view(id="reverse_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("action_reverse", string="Reverse", class_="md-primary")),
            ui.sheet(ui.group(
                ui.field("entry_ids", widget="many2many_tags", readonly=True), ui.field("date"),
                ui.field("reason", placeholder="Booked twice"), ui.field("correct"), name="main",
            )),
            string="Reverse", create=False, delete=False,
        )  # fmt: skip
