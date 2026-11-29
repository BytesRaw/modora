# SPDX-License-Identifier: Apache-2.0
"""Views of countries and currencies, and the company form extended with them."""

from __future__ import annotations

from typing import Any

from modora import models, ui, view


class CompanyViews(models.Model):
    _inherit = "org.company"

    @view(id="company_form_locale", inherit_id="base.company_form")
    def _view_company_form(self) -> Any:
        return ui.inherit(
            ui.after(ui.field("company_registry"), ui.field("country_id"), ui.field("currency_id"))
        )


class CountryViews(models.Model):
    _inherit = "locale.country"

    @view(id="country_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("name"), ui.field("code"), ui.field("currency_id"))

    @view(id="country_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("name"), ui.field("official_name"), name="main"),
                    ui.group(ui.field("code"), ui.field("numeric_code"), ui.field("currency_id"),
                             name="codes"),
                ),
                ui.notebook(
                    ui.page("States",
                            ui.field("state_ids", ui.list(ui.field("name"), ui.field("code"),
                                                          ui.field("type")), nolabel=True),
                            name="states"),
                ),
            )
        )  # fmt: skip

    @view(id="country_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field(
                "name", filter_domain="['|', ('name', 'ilike', self), ('code', '=ilike', self)]"
            ),
            ui.group_by("currency_id"),
        )


class CurrencyViews(models.Model):
    _inherit = "locale.currency"

    @view(id="currency_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("name"), ui.field("full_name"), ui.field("symbol"), ui.field("rate"),
            ui.field("active", widget="boolean"),
        )  # fmt: skip

    @view(id="currency_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("name"), ui.field("full_name"), ui.field("symbol"),
                             ui.field("position"), name="main"),
                    ui.group(ui.field("decimal_places"), ui.field("rounding"), ui.field("active"),
                             name="rounding"),
                ),
                ui.notebook(
                    ui.page("Rates",
                            ui.field("rate_ids", ui.list(ui.field("date"), ui.field("rate")),
                                     nolabel=True),
                            name="rates"),
                ),
            )
        )  # fmt: skip

    @view(id="currency_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field(
                "name", filter_domain="['|', ('name', 'ilike', self), ('full_name', 'ilike', self)]"
            ),
            ui.filter("active", "Active", domain=[("active", "=", True)]),
            ui.filter("archived", "Inactive", domain=[("active", "=", False)]),
        )
