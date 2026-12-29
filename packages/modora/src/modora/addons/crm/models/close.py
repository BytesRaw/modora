# SPDX-License-Identifier: Apache-2.0
"""Winning and losing deals with a reason (a dialog)."""

from __future__ import annotations

from typing import Any

from modora import _, ui, view
from modora.exceptions import UserError
from modora.orm import Command, fields, models


class CrmDealClose(models.TransientModel):
    _name = "crm.deal.close"
    _description = "Close deals"

    deal_ids = fields.Many2many("crm.deal", string="Deals")
    outcome = fields.Selection([("won", "Won"), ("lost", "Lost")], required=True, default="won")
    reason_id = fields.Many2one("crm.close_reason", string="Reason", ondelete="cascade")
    note = fields.Text(string="Why", help="What the others can learn from it.")

    def default_get(self, fields_list: Any) -> dict[str, Any]:
        values = super().default_get(fields_list)
        ids = self.env.context.get("active_ids") or []
        if ids and "deal_ids" in list(fields_list):
            values["deal_ids"] = [Command.set(list(ids))]
        return values

    def _compute_display_name(self) -> None:
        for wizard in self:
            wizard.display_name = "Won" if wizard.outcome == "won" else "Lost"

    def action_close(self) -> dict[str, Any]:
        """Close the deals."""
        self.ensure_one()
        if not self.deal_ids:
            raise UserError(_("Choose the deals to close."))
        self.deal_ids._close(self.outcome, self.reason_id.id, self.note)
        return {"type": "close"}

    @view(id="deal_close_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("action_close", string="Close the deals", class_="md-primary")),
            ui.sheet(ui.group(
                ui.field("outcome"),
                ui.field("reason_id", domain="[('outcome', '=', outcome)]",
                         context="{'default_outcome': outcome}"),
                ui.field("note"),
                ui.field("deal_ids", widget="many2many_tags", options={"no_create": True}),
                name="close",
            )),
            string="Close deals", create=False, delete=False,
        )  # fmt: skip
