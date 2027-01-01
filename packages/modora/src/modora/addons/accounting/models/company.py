# SPDX-License-Identifier: Apache-2.0
"""What accounting adds to companies, contacts and the Settings page."""

from __future__ import annotations

from typing import Any

from modora import _, ui, view
from modora.exceptions import UserError
from modora.orm import fields, models

MONTHS = [("1", "January"), ("2", "February"), ("3", "March"), ("4", "April"), ("5", "May"),
          ("6", "June"), ("7", "July"), ("8", "August"), ("9", "September"), ("10", "October"),
          ("11", "November"), ("12", "December")]  # fmt: skip


class Company(models.Model):
    _inherit = "org.company"

    fiscal_month = fields.Selection(MONTHS, string="Fiscal year begins in", default="1",
                                    required=True)  # fmt: skip

    def write(self, vals: Any) -> bool:
        self.check_access("write")
        if "currency_id" in vals:
            other = self.sudo().filtered(lambda one: one.currency_id.id != vals["currency_id"])
            entries = self.env["accounting.entry"].sudo()
            posted = [("company_id", "in", other.ids), ("state", "=", "posted")]
            if other and entries.search(posted, limit=1):
                raise UserError(_("The books of {company} are kept in {currency}: with posted "
                                  "entries its currency stays.", company=other[0].name,
                                  currency=other[0].currency_id.name or ""))  # fmt: skip
        return super().write(vals)


class SysSettings(models.TransientModel):
    _inherit = "sys.settings"

    fiscal_month = fields.Selection(related="company_id.fiscal_month", readonly=False)

    @view(id="settings_form_accounting", inherit_id="base.settings_form")
    def _view_settings_form(self) -> Any:
        return ui.inherit(ui.inside(ui.sheet(), ui.group(
            ui.group(ui.field("fiscal_month"), name="accounting_year"),
            string="Accounting", name="accounting",
        )))  # fmt: skip


class ContactEntries(models.Model):
    _inherit = "contact.contact"

    @view(id="contact_form_accounting", inherit_id="contact.contact_form")
    def _view_form_accounting(self) -> Any:
        return ui.inherit(ui.inside(
            ui.stat_buttons(),
            ui.stat_button("accounting.action_contact_lines", type="action", string="Ledger",
                           icon="list", counts=True),
        ))  # fmt: skip
