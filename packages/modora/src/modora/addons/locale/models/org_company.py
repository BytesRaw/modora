# SPDX-License-Identifier: Apache-2.0
"""Companies get a country and a currency."""

from __future__ import annotations

from typing import Any

from modora import ui, view
from modora.orm import fields, models


def _default_currency(model: Any) -> Any:
    currency = model.env.ref("locale.currency_USD", raise_if_not_found=False)
    return currency.id if currency else None


class Company(models.Model):
    _inherit = "org.company"

    country_id = fields.Many2one("locale.country", string="Country", ondelete="restrict")
    currency_id = fields.Many2one(
        "locale.currency", string="Currency", default=_default_currency, ondelete="restrict"
    )

    @view(id="company_form_locale", inherit_id="base.company_form")
    def _view_company_form(self) -> Any:
        return ui.inherit(
            ui.after(ui.field("company_registry"), ui.field("country_id"), ui.field("currency_id"))
        )
