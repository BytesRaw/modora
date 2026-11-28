# SPDX-License-Identifier: Apache-2.0
"""Countries (ISO 3166-1) and their first-level subdivisions (ISO 3166-2)."""

from __future__ import annotations

from modora.orm import fields, models


class Country(models.Model):
    _name = "locale.country"
    _description = "Country"
    _order = "name, id"

    name = fields.Char(required=True)
    code = fields.Char(size=2, required=True, help="ISO 3166-1 alpha-2 code, e.g. FR.")
    code3 = fields.Char(size=3, help="ISO 3166-1 alpha-3 code, e.g. FRA.")
    numeric_code = fields.Char(size=3, help="ISO 3166-1 numeric code, e.g. 250.")
    official_name = fields.Char()
    currency_id = fields.Many2one("locale.currency", string="Currency", ondelete="set null")
    state_ids = fields.One2many("locale.country.state", "country_id", string="States")
    active = fields.Boolean(default=True)

    _code_unique = models.UniqueIndex("code", message="Country codes must be unique.")


class CountryState(models.Model):
    _name = "locale.country.state"
    _description = "Country State"
    _order = "country_id, name, id"

    country_id = fields.Many2one("locale.country", required=True, ondelete="cascade", index=True)
    name = fields.Char(required=True)
    code = fields.Char(required=True, help="Subdivision code within the country, e.g. CA.")
    type = fields.Char(help="Kind of subdivision: state, province, region, …")

    _country_code_unique = models.UniqueIndex(
        "country_id", "code", message="State codes must be unique per country."
    )
