# SPDX-License-Identifier: Apache-2.0
"""Industries of companies and bank accounts of contacts."""

from __future__ import annotations

from typing import Any

from modora import _, ui, view
from modora.addons.contact.models.checks import (
    compact,
    format_iban,
    iban_problem,
    looks_like_iban,
)
from modora.exceptions import ValidationError
from modora.orm import api, fields, models


class ContactIndustry(models.Model):
    _name = "contact.industry"
    _description = "Industry"
    _custom_fields = True
    _order = "name"

    name = fields.Char(required=True, translate=True)
    full_name = fields.Char(translate=True, help="A longer description of the industry.")
    active = fields.Boolean(default=True)

    _name_unique = models.UniqueIndex("name", message="Industry names must be unique.")

    @view(id="industry_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("name"), ui.field("full_name"), ui.custom_fields(), editable="bottom"
        )

    @view(id="industry_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(ui.group(ui.field("name"), ui.field("full_name"),
                                         ui.field("active"), ui.custom_fields(), name="main")))  # fmt: skip

    @view(id="industry_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name"),
            ui.filter("archived", "Archived", domain=[("active", "=", False)]),
            ui.custom_fields(),
        )


class ContactBankAccount(models.Model):
    _name = "contact.bank_account"
    _description = "Bank account"
    _custom_fields = True
    _order = "contact_id, sequence, id"

    contact_id = fields.Many2one("contact.contact", string="Holder", required=True,
                                 ondelete="cascade", index=True)  # fmt: skip
    acc_number = fields.Char(string="Account number", required=True,
                             help="An IBAN is checked and stored without spaces.")  # fmt: skip
    acc_type = fields.Selection([("iban", "IBAN"), ("bank", "Other")], string="Type",
                                compute="_compute_acc_type")  # fmt: skip
    holder_name = fields.Char(string="Holder name", help="Empty: the holder's name.")
    bank_name = fields.Char(string="Bank")
    bic = fields.Char(string="BIC", help="The bank's SWIFT/BIC code.")
    currency_id = fields.Many2one("locale.currency", string="Currency", ondelete="restrict")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)

    _number_unique = models.UniqueIndex(
        "contact_id", "acc_number", message="The contact already has this account."
    )

    @api.depends("acc_number")
    def _compute_acc_type(self) -> None:
        for account in self:
            account.acc_type = "iban" if looks_like_iban(account.acc_number) else "bank"

    @api.depends("acc_number", "bank_name")
    def _compute_display_name(self) -> None:
        for account in self:
            number = account.acc_number or ""
            label = format_iban(number) if looks_like_iban(number) else number
            account.display_name = f"{label} ({account.bank_name})" if account.bank_name else label

    @staticmethod
    def _clean(vals: dict[str, Any]) -> dict[str, Any]:
        number = vals.get("acc_number")
        if number and looks_like_iban(number):
            vals = {**vals, "acc_number": compact(number)}
        if vals.get("bic"):
            vals = {**vals, "bic": compact(vals["bic"])}
        return vals

    def create(self, vals_list: Any) -> Any:
        return super().create([self._clean(vals) for vals in vals_list])

    def write(self, vals: dict[str, Any]) -> bool:
        return super().write(self._clean(vals))

    @api.constrains("acc_number", "bic")
    def _check_number(self) -> None:
        for account in self:
            if looks_like_iban(account.acc_number):
                problem = iban_problem(account.acc_number)
                if problem:
                    raise ValidationError(
                        _(
                            "{acc_number}: {problem}",
                            acc_number=format_iban(account.acc_number),
                            problem=problem,
                        )
                    )
            bic = account.bic
            if bic and (len(bic) not in (8, 11) or not bic.isalnum() or not bic[:6].isalpha()):
                raise ValidationError(_("{bic} is not a BIC: 8 or 11 letters and digits.", bic=bic))

    @view(id="bank_account_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("acc_number"), ui.field("bank_name"), ui.field("bic"),
                       ui.field("holder_name"), ui.field("currency_id"), ui.custom_fields())  # fmt: skip

    @view(id="bank_account_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("acc_number"), ui.field("acc_type"),
                             ui.field("holder_name"), ui.custom_fields(), name="account"),
                    ui.group(ui.field("bank_name"), ui.field("bic"), ui.field("currency_id"),
                             name="bank"),
                ),
            )
        )  # fmt: skip
