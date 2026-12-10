# SPDX-License-Identifier: Apache-2.0
"""Contacts: companies and the people working for them."""

from __future__ import annotations

from typing import Any, ClassVar

from modora import ui, view
from modora.addons.base.models.sys_merge import merge_records
from modora.data import Command
from modora.exceptions import UserError, ValidationError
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

    @view(id="tag_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("name"), ui.field("color"))

    @view(id="tag_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(ui.group(ui.field("name"), ui.field("color"), name="main")))

    @view(id="tag_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(ui.field("name"))


class Contact(models.Model):
    _name = "contact.contact"
    _description = "Contact"
    _order = "name, id"
    _custom_fields = True
    _duplicate_keys: ClassVar[dict[str, str]] = {
        "email": "email",
        "phone": "phone",
        "mobile": "phone",
        "name": "name",
    }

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

    def action_merge_duplicates(self) -> dict[str, Any]:
        """Open the merge assistant on this contact and the contacts that duplicate it."""
        self.ensure_one()
        wizard = self.env["contact.merge"].with_context(active_id=self.id).create({})
        action = self.env["sys.action"].load_action("contact.action_merge")
        return {**action, "res_id": wizard.id}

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

    @view(id="contact_kanban", type="kanban")
    def _view_kanban(self) -> Any:
        return ui.kanban(
            ui.div(
                ui.field("image", widget="image", options={"size": 48}),
                ui.div(
                    ui.div(ui.field("display_name"), class_="md-card-title"),
                    ui.field("function", invisible="not function"),
                    ui.field("email", invisible="not email"),
                    ui.field("city", invisible="not city"),
                    ui.field("tag_ids", widget="many2many_tags", invisible="not tag_ids"),
                    class_="md-card-body",
                ),
                class_="md-card-row",
            ),
            default_order="name",
        )

    @view(id="contact_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("display_name", string="Name"),
            ui.field("function", optional="hide"),
            ui.field("email"),
            ui.field("phone"),
            ui.field("city"),
            ui.field("country_id"),
            ui.field("tag_ids", widget="many2many_tags"),
            ui.custom_fields(),
            default_order="name",
        )

    @view(id="contact_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("action_merge_duplicates", string="Merge duplicates")),
            ui.sheet(
                ui.group(
                    ui.group(
                        ui.field("is_company"),
                        ui.field("name", placeholder="Name"),
                        ui.field("parent_id", invisible="is_company", placeholder="Company",
                                 domain="[('is_company', '=', True), ('id', '!=', id)]"),
                        ui.field("function", invisible="is_company", placeholder="e.g. Sales Director"),
                        ui.field("tag_ids", widget="many2many_tags"),
                        name="identity",
                    ),
                    ui.group(
                        ui.field("image", widget="image"),
                        ui.field("email", widget="email"),
                        ui.field("phone"),
                        ui.field("mobile"),
                        ui.field("website"),
                        ui.custom_fields(),
                        name="channels",
                    ),
                ),
                ui.group(
                    ui.field("street", placeholder="Street"),
                    ui.field("street2", placeholder="Street 2"),
                    ui.field("zip"),
                    ui.field("city"),
                    ui.field("state_id", domain="[('country_id', '=', country_id)]"),
                    ui.field("country_id"),
                    string="Address",
                    name="address",
                ),
                ui.notebook(
                    ui.page(
                        "Contacts",
                        ui.field(
                            "child_ids",
                            ui.list(ui.field("name"), ui.field("function"), ui.field("email"),
                                    ui.field("phone")),
                            nolabel=True,
                            context="{'default_is_company': False}",
                        ),
                        name="contacts",
                        invisible="not is_company",
                    ),
                    ui.page("Notes", ui.field("comment", nolabel=True), name="notes"),
                    ui.page("Other", ui.group(ui.field("ref"), ui.field("active"), name="other"),
                            name="other"),
                ),
            )
        )  # fmt: skip

    @view(id="contact_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name", filter_domain="['|', '|', ('name', 'ilike', self), "
                                           "('email', 'ilike', self), ('ref', '=ilike', self)]"),
            ui.field("email"),
            ui.field("parent_id"),
            ui.field("tag_ids"),
            ui.field("country_id"),
            ui.custom_fields(),
            ui.filter("companies", "Companies", domain=[("is_company", "=", True)]),
            ui.filter("people", "People", domain=[("is_company", "=", False)]),
            ui.separator(),
            ui.filter("archived", "Archived", domain=[("active", "=", False)]),
            ui.group_by("parent_id", "Company"),
            ui.group_by("country_id"),
            ui.group_by("is_company", "Company or person"),
        )  # fmt: skip


class ContactMerge(models.TransientModel):
    _name = "contact.merge"
    _description = "Merge Contacts"

    contact_ids = fields.Many2many("contact.contact", string="Contacts to merge")
    target_id = fields.Many2one("contact.contact", string="Keep", ondelete="cascade",
                                help="The contact that stays; the others are merged into it.")  # fmt: skip
    reasons = fields.Text("Why they match", readonly=True)

    def _compute_display_name(self) -> None:
        for wizard in self:
            wizard.display_name = "Merge contacts"

    def default_get(self, fields_list: Any) -> dict[str, Any]:
        values = super().default_get(fields_list)
        active_id = self.env.context.get("active_id")
        if not active_id:
            return values
        contact = self.env["contact.contact"].browse(active_id).exists()
        if not contact:
            return values
        found = contact.find_duplicates().get(contact.id, {})
        ids = [contact.id, *found]
        values["contact_ids"] = [Command.set(ids)]
        values["target_id"] = min(ids)  # the oldest stays
        labels = {c.id: c.display_name for c in contact.browse(list(found))}
        values["reasons"] = (
            "\n".join(f"{labels[other]}: same {', '.join(names)}" for other, names in found.items())
            or "No duplicates found: add the contacts to merge."
        )
        return values

    def action_merge(self) -> dict[str, Any]:
        """Merge the contacts into the one kept and open it."""
        self.ensure_one()
        target = self.target_id
        if not target or target not in self.contact_ids:
            raise UserError("Choose the contact to keep among the contacts to merge.")
        merge_records(target, self.contact_ids - target)
        action = self.env["sys.action"].load_action("contact.action_contacts")
        return {**action, "res_id": target.id, "target": "main"}

    @view(id="contact_merge_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("action_merge", string="Merge",
                                confirm="The other contacts are deleted once merged.")),
            ui.sheet(
                ui.group(
                    ui.field("contact_ids", widget="many2many_tags"),
                    ui.field("target_id", domain="[('id', 'in', contact_ids)]"),
                    ui.field("reasons"),
                    name="merge",
                ),
            ),
            string="Merge contacts", create=False, delete=False,
        )  # fmt: skip
