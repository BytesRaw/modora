# SPDX-License-Identifier: Apache-2.0
"""The Localization section of the Settings page: the company's country and currency, and
whether users work with several currencies."""

from __future__ import annotations

from typing import Any

from modora import ui, view
from modora.orm import fields, models


class SysSettingsLocale(models.TransientModel):
    _inherit = "sys.settings"

    company_country_id = fields.Many2one(
        "locale.country", related="company_id.country_id", readonly=False, string="Country"
    )
    company_currency_id = fields.Many2one(
        "locale.currency", related="company_id.currency_id", readonly=False, string="Currency",
        help="The currency the company keeps its accounts in.",
    )  # fmt: skip
    group_multi_currency = fields.Boolean(
        "Multiple currencies", implies_group="locale.group_multi_currency",
        help="Show currencies and exchange rates to users.",
    )  # fmt: skip

    @view(id="settings_form_locale", inherit_id="base.settings_form")
    def _view_settings_form(self) -> Any:
        return ui.inherit(
            ui.inside(
                ui.sheet(),
                ui.group(
                    ui.group(ui.field("company_country_id"), ui.field("company_currency_id"),
                             name="locale_company"),
                    ui.group(ui.field("group_multi_currency"), name="locale_currencies"),
                    string="Localization", name="locale",
                ),
            )
        )  # fmt: skip
