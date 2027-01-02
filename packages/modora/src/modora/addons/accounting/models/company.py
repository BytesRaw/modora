# SPDX-License-Identifier: Apache-2.0
"""What accounting adds to companies, contacts and the Settings page."""

from __future__ import annotations

from typing import Any

from modora import _, ui, view
from modora.exceptions import UserError, ValidationError
from modora.orm import api, fields, models

MONTHS = [("1", "January"), ("2", "February"), ("3", "March"), ("4", "April"), ("5", "May"),
          ("6", "June"), ("7", "July"), ("8", "August"), ("9", "September"), ("10", "October"),
          ("11", "November"), ("12", "December")]  # fmt: skip


class Company(models.Model):
    _inherit = "org.company"

    fiscal_month = fields.Selection(MONTHS, string="Fiscal year begins in", default="1",
                                    required=True)  # fmt: skip
    exchange_gain_account_id = fields.Many2one(
        "accounting.account", string="Exchange gains", ondelete="restrict",
        domain="[('company_id', '=', id)]",
    )  # fmt: skip
    exchange_loss_account_id = fields.Many2one(
        "accounting.account", string="Exchange losses", ondelete="restrict",
        domain="[('company_id', '=', id)]",
    )  # fmt: skip
    exchange_journal_id = fields.Many2one(
        "accounting.journal", string="Journal of exchange differences", ondelete="restrict",
        domain="[('company_id', '=', id)]", help="Without one, the first general journal.",
    )  # fmt: skip

    @api.constrains("exchange_gain_account_id", "exchange_loss_account_id", "exchange_journal_id")
    def _check_exchange(self) -> None:
        for company in self.sudo():
            for one in (company.exchange_gain_account_id, company.exchange_loss_account_id,
                        company.exchange_journal_id):  # fmt: skip
                if one and one.company_id != company:
                    raise ValidationError(_("{record} belongs to another company.",
                                            record=one.display_name))  # fmt: skip

    @api.private
    def _exchange_accounts(self) -> dict[str, Any]:
        """Where the differences of this company are booked: ``journal``, ``gain``, ``loss``."""
        self.ensure_one()
        journal = self.exchange_journal_id or self.env["accounting.journal"].search(
            [("company_id", "=", self.id), ("kind", "=", "general")], limit=1
        )  # fmt: skip
        gain, loss = self.exchange_gain_account_id, self.exchange_loss_account_id
        if not (gain and loss and journal):
            raise UserError(_("Exchange rates left a difference. Say in Settings > Accounting "
                              "which accounts take the gains and losses of {company}.",
                              company=self.name))  # fmt: skip
        return {"journal": journal, "gain": gain, "loss": loss}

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
    exchange_gain_account_id = fields.Many2one(
        related="company_id.exchange_gain_account_id", readonly=False,
        domain="[('company_id', '=', company_id)]",
    )  # fmt: skip
    exchange_loss_account_id = fields.Many2one(
        related="company_id.exchange_loss_account_id", readonly=False,
        domain="[('company_id', '=', company_id)]",
    )  # fmt: skip
    exchange_journal_id = fields.Many2one(
        related="company_id.exchange_journal_id", readonly=False,
        domain="[('company_id', '=', company_id)]",
    )  # fmt: skip

    @view(id="settings_form_accounting", inherit_id="base.settings_form")
    def _view_settings_form(self) -> Any:
        return ui.inherit(ui.inside(ui.sheet(), ui.group(
            ui.group(ui.field("fiscal_month"), name="accounting_year"),
            ui.group(ui.field("exchange_gain_account_id"), ui.field("exchange_loss_account_id"),
                     ui.field("exchange_journal_id"), name="accounting_exchange"),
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
