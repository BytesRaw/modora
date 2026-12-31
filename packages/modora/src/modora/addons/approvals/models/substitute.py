# SPDX-License-Identifier: Apache-2.0
"""Who decides for somebody who is away."""

from __future__ import annotations

from typing import Any

from modora import _, _for, ui, view
from modora.exceptions import ValidationError
from modora.orm import api, fields, models
from modora.tools.formatting import format_field


class ApprovalSubstitute(models.Model):
    _name = "approval.substitute"
    _description = "Substitute for approvals"
    _order = "date_from desc, id desc"

    user_id = fields.Many2one("auth.user", string="Who is away", required=True, index=True,
                              default=lambda self: self.env.uid, ondelete="cascade")  # fmt: skip
    substitute_id = fields.Many2one("auth.user", string="Substitute", required=True, index=True,
                                    ondelete="cascade",
                                    help="Decides beside them, not instead of them.")  # fmt: skip
    date_from = fields.Date(string="From", required=True, default=fields.Date.today)
    date_to = fields.Date(string="To", required=True, help="This day included.")

    _dates = models.Constraint("date_to >= date_from", "The last day is before the first one.")

    def _compute_display_name(self) -> None:
        for row in self:
            row.display_name = _("{substitute} for {user}", substitute=row.substitute_id.name,
                                 user=row.user_id.name)  # fmt: skip

    @api.constrains("user_id", "substitute_id")
    def _check_other(self) -> None:
        for row in self:
            if row.user_id == row.substitute_id:
                raise ValidationError(_("Choose somebody else than the person who is away."))

    def create(self, vals_list: Any) -> Any:
        """Whoever becomes a substitute is told."""
        rows = super().create(vals_list)
        self.env["mail.inbox"].sudo()._notify(
            {"user_id": row.substitute_id.id, "author_id": self.env.uid, "kind": "message",
             "summary": _for(
                 row.substitute_id.lang, "You approve for {user} from {start} to {end}",
                 user=row.user_id.name, start=format_field(row, "date_from"),
                 end=format_field(row, "date_to"))}
            for row in rows.sudo()
        )  # fmt: skip
        return rows

    @api.model
    @api.private
    def _today(self, *domain: Any) -> Any:
        today = fields.Date.today(self)
        return self.sudo().search([("date_from", "<=", today), ("date_to", ">=", today), *domain])

    @api.model
    @api.private
    def _acts_for(self, uid: int) -> list[int]:
        """``uid``, and the users they decide for today."""
        return [uid, *self._today(("substitute_id", "=", uid)).mapped("user_id").ids]

    @view(id="substitute_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("user_id", widget="many2one_avatar"),
                       ui.field("substitute_id", widget="many2one_avatar"),
                       ui.field("date_from"), ui.field("date_to"))  # fmt: skip

    @view(id="substitute_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(ui.group(
            ui.group(ui.field("user_id"), ui.field("substitute_id"), name="who"),
            ui.group(ui.field("date_from"), ui.field("date_to"), name="when"),
        )))  # fmt: skip
