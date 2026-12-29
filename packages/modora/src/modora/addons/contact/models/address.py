# SPDX-License-Identifier: Apache-2.0
"""Postal addresses: the fields and checks contacts and their extra addresses share, and
``contact.address`` (delivery, billing and other addresses of a contact)."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from modora import _, ui, view
from modora.addons.contact.models.checks import normalize_phone
from modora.exceptions import ValidationError
from modora.orm import api, fields, models

ADDRESS_FIELDS = ("street", "street2", "zip", "city", "state_id", "country_id")
ADDRESS_TYPES = [("delivery", "Delivery"), ("billing", "Billing"), ("other", "Other")]
PHONE_FIELDS = ("phone", "mobile")


class AddressMixin(models.AbstractModel):
    """Street, city, state and country, with the checks every address gets.

    Address validation hook: override :meth:`_address_problems` (calling ``super()``) to add
    rules, for example a postcode format per country; each problem refuses the write.
    """

    _name = "contact.address.mixin"
    _description = "Postal address"

    street = fields.Char()
    street2 = fields.Char()
    zip = fields.Char()
    city = fields.Char()
    state_id = fields.Many2one("locale.country.state", string="State", ondelete="restrict")
    country_id = fields.Many2one("locale.country", string="Country", ondelete="restrict")

    @api.private
    def _address_problems(self) -> dict[int, list[str]]:
        """``{record id: [problem, …]}`` for the addresses of these records that are wrong."""
        problems: dict[int, list[str]] = defaultdict(list)
        for record in self:
            state = record.state_id
            if state and state.country_id != record.country_id:
                problems[record.id].append(
                    _(
                        "{state} is not a state of {country}.",
                        state=state.name,
                        country=record.country_id.name,
                    )
                    if record.country_id
                    else _("{state} needs its country.", state=state.name)
                )
        return problems

    @api.constrains(*ADDRESS_FIELDS)
    def _check_address(self) -> None:
        problems = self._address_problems()
        if problems:
            raise ValidationError(" ".join(p for found in problems.values() for p in found))

    @api.onchange("country_id")
    def _onchange_country_id(self) -> None:
        state = self.state_id
        if state and state.country_id != self.country_id:
            self.state_id = self.env["locale.country.state"]

    @api.private
    def _normalize_phones(self, vals_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """``vals_list`` with phone numbers in E.164, read in the country of each new record
        (else the current company's); one query for all the countries."""
        if not any(vals.get(name) for vals in vals_list for name in PHONE_FIELDS):
            return vals_list
        countries = {vals.get("country_id") for vals in vals_list} - {None, False}
        codes = self._country_codes(countries)
        default = self._default_region()
        result = []
        for vals in vals_list:
            region = codes.get(vals.get("country_id")) or default
            result.append(_with_phones(vals, region))
        return result

    @api.private
    def _country_codes(self, ids: set[Any]) -> dict[Any, str]:
        countries = self.env["locale.country"].sudo().browse(sorted(ids))
        return {country.id: country.code for country in countries}

    @api.private
    def _default_region(self) -> str | None:
        return self.env.company.sudo().country_id.code or None

    @api.private
    def _phone_groups(self, vals: dict[str, Any]) -> list[tuple[Any, dict[str, Any]]]:
        """``[(records, vals)]``: these records split by the country their numbers are read
        in, each with the numbers of ``vals`` normalised for it (one group, all the records,
        when ``vals`` has no number or sets the country)."""
        if not any(vals.get(name) for name in PHONE_FIELDS):
            return [(self, vals)]
        if vals.get("country_id"):
            region = self._country_codes({vals["country_id"]}).get(vals["country_id"])
            return [(self, _with_phones(vals, region or self._default_region()))]
        default = self._default_region()
        groups: dict[str | None, Any] = defaultdict(lambda: self.browse())
        for record in self:
            groups[record.country_id.code or default] |= record
        return [(records, _with_phones(vals, region)) for region, records in groups.items()]


def _with_phones(vals: dict[str, Any], region: str | None) -> dict[str, Any]:
    if not any(vals.get(name) for name in PHONE_FIELDS):
        return vals
    vals = dict(vals)
    for name in PHONE_FIELDS:
        if vals.get(name):
            vals[name] = normalize_phone(vals[name], region)
    return vals


class ContactAddress(models.Model):
    _name = "contact.address"
    _inherit = "contact.address.mixin"
    _description = "Contact address"
    _custom_fields = True
    _order = "contact_id, type, sequence, id"

    contact_id = fields.Many2one("contact.contact", string="Contact", required=True,
                                 ondelete="cascade", index=True)  # fmt: skip
    type = fields.Selection(ADDRESS_TYPES, default="delivery", required=True)
    name = fields.Char(string="Recipient", help="Empty: the contact's name.")
    phone = fields.Char()
    email = fields.Char()
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)

    @api.depends("name", "contact_id.name", "type", "city")
    def _compute_display_name(self) -> None:
        labels = dict(ADDRESS_TYPES)
        for address in self:
            place = ", ".join(
                p for p in (address.name or address.contact_id.name, address.city) if p
            )
            address.display_name = f"{labels.get(address.type, '')}: {place}"

    def create(self, vals_list: Any) -> Any:
        return super().create(self._normalize_phones(vals_list))

    def write(self, vals: dict[str, Any]) -> bool:
        groups = self._phone_groups(vals)
        if len(groups) > 1:  # each group is then a single one
            return all(records.write(group_vals) for records, group_vals in groups)
        return super().write(groups[0][1])

    @view(id="address_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("type"), ui.field("name"), ui.field("street"), ui.field("zip"),
            ui.field("city"), ui.field("country_id"), ui.field("phone"), ui.custom_fields(),
        )  # fmt: skip

    @view(id="address_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("type"), ui.field("name"),
                             ui.field("phone", widget="phone"),
                             ui.field("email", widget="email"), ui.custom_fields(), name="who"),
                    ui.group(ui.field("street"), ui.field("street2"), ui.field("zip"),
                             ui.field("city"),
                             ui.field("state_id", domain="[('country_id', '=', country_id)]"),
                             ui.field("country_id"), name="where"),
                ),
            )
        )  # fmt: skip
