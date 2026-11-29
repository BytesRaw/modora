# SPDX-License-Identifier: Apache-2.0
"""Contacts: companies and the people working for them."""

from __future__ import annotations

from modora.exceptions import ValidationError
from modora.orm import api, fields, models

ADDRESS_FIELDS = ("street", "street2", "zip", "city", "state_id", "country_id")


class ContactTag(models.Model):
    _name = "contact.tag"
    _description = "Contact tag"
    _order = "name"

    name = fields.Char(required=True)
    color = fields.Integer()
    contact_ids = fields.Many2many("contact.contact", string="Contacts")

    _name_unique = models.UniqueIndex("name", message="Tag names must be unique.")


class Contact(models.Model):
    _name = "contact.contact"
    _description = "Contact"
    _order = "name, id"

    name = fields.Char(required=True, index=True)
    is_company = fields.Boolean(string="Is a company")
    parent_id = fields.Many2one("contact.contact", string="Company", index=True,
                                ondelete="set null")  # fmt: skip
    child_ids = fields.One2many("contact.contact", "parent_id", string="Contacts")
    function = fields.Char(string="Job position")
    email = fields.Char()
    phone = fields.Char()
    mobile = fields.Char()
    website = fields.Char()
    street = fields.Char()
    street2 = fields.Char()
    zip = fields.Char()
    city = fields.Char()
    state_id = fields.Many2one("locale.country.state", string="State", ondelete="restrict")
    country_id = fields.Many2one("locale.country", string="Country", ondelete="restrict")
    tag_ids = fields.Many2many("contact.tag", string="Tags")
    ref = fields.Char(string="Reference")
    comment = fields.Text(string="Notes")
    image = fields.Binary(attachment=True)
    color = fields.Integer()
    active = fields.Boolean(default=True)
    contact_count = fields.Integer(compute="_compute_contact_count", string="Contacts")

    @api.depends("name", "parent_id.name", "is_company")
    def _compute_display_name(self) -> None:
        for contact in self:
            company = contact.parent_id
            if company and not contact.is_company:
                contact.display_name = f"{company.name}, {contact.name}"
            else:
                contact.display_name = contact.name or ""

    @api.depends("child_ids")
    def _compute_contact_count(self) -> None:
        for contact in self:
            contact.contact_count = len(contact.child_ids)

    @api.constrains("parent_id")
    def _check_parent(self) -> None:
        for contact in self:
            seen = {contact.id}
            parent = contact.parent_id
            while parent:
                if parent.id in seen:
                    raise ValidationError(f"{contact.name} cannot belong to itself.")
                seen.add(parent.id)
                parent = parent.parent_id

    @api.onchange("parent_id")
    def _onchange_parent_id(self) -> None:
        """A person joining a company gets its address, unless they have one."""
        company = self.parent_id
        if company and not self.is_company and not any(self[f] for f in ADDRESS_FIELDS):
            for name in ADDRESS_FIELDS:
                self[name] = company[name]

    @api.onchange("country_id")
    def _onchange_country_id(self) -> None:
        state = self.state_id
        if state and state.country_id != self.country_id:
            self.state_id = self.env["locale.country.state"]
