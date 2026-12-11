# SPDX-License-Identifier: Apache-2.0
"""Contacts whose email address bounced (set by incoming delivery reports)."""

from __future__ import annotations

from typing import Any

from modora.exceptions import UserError
from modora.orm import api, fields, models


class ContactMail(models.Model):
    _inherit = "contact.contact"

    email_bounced = fields.Datetime(string="Email bounced", readonly=True, copy=False,
                                    help="When an email to this address last bounced; "
                                    "cleared when the address changes.")  # fmt: skip

    def write(self, vals: dict[str, Any]) -> bool:
        if "email" in vals and "email_bounced" not in vals:
            vals = {**vals, "email_bounced": False}
        return super().write(vals)

    @api.private
    def _erase_personal_data(self) -> None:
        users = (
            self.env["auth.user"]
            .sudo()
            .with_context(active_test=False)
            .search([("contact_id", "in", self.ids)])
        )
        if users:
            names = ", ".join(sorted(users.mapped("login")))
            raise UserError(f"These contacts belong to users ({names}): remove the users first.")
        super()._erase_personal_data()
