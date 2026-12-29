# SPDX-License-Identifier: Apache-2.0
"""Contacts: companies and the people working for them."""

from __future__ import annotations

from typing import Any, ClassVar

from modora import _, ui, view
from modora.addons.base.models.sys_merge import merge_records
from modora.addons.base.models.sys_privacy import erase_personal_data
from modora.addons.contact.models.address import ADDRESS_FIELDS
from modora.addons.contact.models.checks import compact, tax_id_problem
from modora.data import Command
from modora.exceptions import UserError, ValidationError
from modora.orm import api, fields, models

#: What erasing a contact keeps of it.
ERASED_NAME = "Erased contact"


class ContactTag(models.Model):
    _name = "contact.tag"
    _description = "Contact tag"
    _custom_fields = True
    _order = "name"

    name = fields.Char(required=True)
    color = fields.Integer()
    contact_ids = fields.Many2many("contact.contact", string="Contacts")

    _name_unique = models.UniqueIndex("name", message="Tag names must be unique.")

    @view(id="tag_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("name"), ui.field("color"), ui.custom_fields())

    @view(id="tag_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(ui.group(ui.field("name"), ui.field("color"), ui.custom_fields(), name="main"))
        )

    @view(id="tag_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(ui.field("name"), ui.custom_fields())


class Contact(models.Model):
    _name = "contact.contact"
    _inherit = "contact.address.mixin"
    _description = "Contact"
    _order = "name, id"
    _custom_fields = True
    _personal_data = True
    _search_fields = ("name", "email", "phone", "mobile", "ref", "tax_id")
    _duplicate_keys: ClassVar[dict[str, str]] = {
        "email": "email",
        "phone": "phone",
        "mobile": "phone",
        "name": "name",
    }

    name = fields.Char(required=True, index=True)
    is_company = fields.Boolean(string="Is a company")
    parent_id = fields.Many2one("contact.contact", string="Company", index=True,
                                ondelete="set null",
                                help="A person's company, or the group a company belongs to.")  # fmt: skip
    child_ids = fields.One2many("contact.contact", "parent_id", string="Contacts")
    root_company_id = fields.Many2one("contact.contact", string="Group",
                                      compute="_compute_root_company_id",
                                      help="The company at the top of this contact's hierarchy.")  # fmt: skip
    subsidiary_ids = fields.Many2many("contact.contact", string="Subsidiaries",
                                      compute="_compute_subsidiary_ids")  # fmt: skip
    function = fields.Char(string="Job position")
    email = fields.Char()
    phone = fields.Char(help="Stored in international format (E.164) when it is a valid number.")
    mobile = fields.Char(help="Stored in international format (E.164) when it is a valid number.")
    website = fields.Char()
    industry_id = fields.Many2one("contact.industry", string="Industry", ondelete="restrict")
    tax_id = fields.Char(string="Tax ID", index=True,
                         help="VAT or other tax number, stored without spaces.")  # fmt: skip
    address_ids = fields.One2many("contact.address", "contact_id", string="Addresses")
    bank_ids = fields.One2many("contact.bank_account", "contact_id", string="Bank accounts")
    erased = fields.Datetime(string="Personal data erased", readonly=True, copy=False)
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

    @api.depends("parent_id")
    def _compute_root_company_id(self) -> None:
        for contact in self:
            root, seen = contact, {contact.id}
            while root.parent_id and root.parent_id.id not in seen:
                root = root.parent_id
                seen.add(root.id)
            contact.root_company_id = root if root.is_company else root.browse()

    @api.depends("child_ids.is_company")
    def _compute_subsidiary_ids(self) -> None:
        for contact in self:
            contact.subsidiary_ids = contact.child_ids.filtered("is_company")

    def create(self, vals_list: Any) -> Any:
        return super().create([_clean(vals) for vals in self._normalize_phones(vals_list)])

    def write(self, vals: dict[str, Any]) -> bool:
        groups = self._phone_groups(_clean(vals))
        if len(groups) > 1:  # each group is then a single one
            return all(records.write(group_vals) for records, group_vals in groups)
        return super().write(groups[0][1])

    @api.private
    def _tax_id_problems(self) -> dict[int, str]:
        """Tax id validation hook: ``{record id: problem}`` (override to add national rules,
        calling ``super()``)."""
        problems = {}
        for contact in self:
            problem = tax_id_problem(contact.tax_id, contact.country_id.code)
            if problem:
                problems[contact.id] = problem
        return problems

    @api.constrains("tax_id", "country_id")
    def _check_tax_id(self) -> None:
        problems = self._tax_id_problems()
        if problems:
            raise ValidationError(
                " ".join(f"{self.browse(i).name}: {p}" for i, p in problems.items())
            )

    @api.readonly
    def address_get(self, kind: str) -> dict[int, Any]:
        """The ``kind`` address (delivery, billing, other) of each contact: its own, else its
        company's (up the hierarchy), else the contact itself. ``{contact id: record}`` where a
        record is a ``contact.address`` or a ``contact.contact``; one query for the batch."""
        chains = {}
        for contact in self:
            chain, seen = [contact], {contact.id}
            while chain[-1].parent_id and chain[-1].parent_id.id not in seen:
                chain.append(chain[-1].parent_id)
                seen.add(chain[-1].id)
            chains[contact.id] = chain
        everyone = sorted({c.id for chain in chains.values() for c in chain})
        found = self.env["contact.address"].search(
            [("contact_id", "in", everyone), ("type", "=", kind)], order="sequence, id"
        )
        first: dict[int, Any] = {}
        for address in found:
            first.setdefault(address.contact_id.id, address)
        result: dict[int, Any] = {}
        for id_, chain in chains.items():
            result[id_] = next((first[c.id] for c in chain if c.id in first), chain[0])
        return result

    @api.constrains("parent_id")
    def _check_parent(self) -> None:
        for contact in self:
            seen = {contact.id}
            parent = contact.parent_id
            while parent:
                if parent.id in seen:
                    raise ValidationError(
                        _("{contact} cannot belong to itself.", contact=contact.name)
                    )
                seen.add(parent.id)
                parent = parent.parent_id

    @api.readonly
    def action_export_personal_data(self) -> dict[str, Any]:
        """Download everything stored about this contact (a JSON file)."""
        self.ensure_one()
        self.check_access("read")
        return {"type": "url", "url": f"/web/personal-data/{self._name}/{self.id}",
                "target": "new"}  # fmt: skip

    def action_erase_personal_data(self) -> bool:
        """Anonymise this contact everywhere it is referenced (cannot be undone)."""
        erase_personal_data(self)
        return True

    @api.private
    def _personal_texts(self) -> list[str]:
        texts: list[str] = []
        for contact in self.sudo():
            texts += [contact.name, contact.email, contact.phone, contact.mobile, contact.tax_id]
            texts += [contact.street, contact.street2]
            for address in contact.address_ids:
                texts += [address.name, address.email, address.phone, address.street]
        return [t for t in texts if t]

    @api.private
    def _erase_personal_data(self) -> None:
        sudo = self.sudo()
        sudo.address_ids.unlink()
        sudo.bank_ids.unlink()
        values: dict[str, Any] = {
            name: False for name, field in self._fields.items()
            if field.entered and not field.keyed and not field.readonly
            and field.type in ("char", "text", "html", "binary", "many2one", "date", "datetime")
            and name not in ("parent_id",)
        }  # fmt: skip
        values.update(name=ERASED_NAME, tag_ids=[Command.clear()], active=False,
                      erased=fields.Datetime.now())  # fmt: skip
        if "custom" in self._fields:
            values["custom"] = {}
        sudo.with_context(active_test=False).write(values)

    @api.readonly
    def action_merge_duplicates(self) -> dict[str, Any]:
        """Open the merge assistant on this contact and the contacts that duplicate it."""
        self.ensure_one()
        action = self.env["sys.action"].load_action("contact.action_merge")
        return {**action, "context": {"active_id": self.id}}

    @api.onchange("parent_id")
    def _onchange_parent_id(self) -> None:
        """A person joining a company gets its address, unless they have one."""
        company = self.parent_id
        if company and not self.is_company and not any(self[f] for f in ADDRESS_FIELDS):
            for name in ADDRESS_FIELDS:
                self[name] = company[name]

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
                    ui.field(
                        "tag_ids",
                        widget="many2many_tags",
                        invisible="not tag_ids",
                        options={"color_field": "color"},
                    ),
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
            ui.field("tag_ids", widget="many2many_tags", options={"color_field": "color"}),
            ui.custom_fields(),
            default_order="name",
        )

    @view(id="contact_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(
                ui.button("action_merge_duplicates", string="Merge duplicates", invisible="erased"),
                ui.button("action_export_personal_data", string="Export personal data"),
                ui.button("action_erase_personal_data", string="Erase personal data",
                          invisible="erased",
                          confirm="Erase this contact's personal data everywhere? "
                                  "This cannot be undone."),
            ),
            ui.sheet(
                ui.stat_buttons(
                    ui.stat_button("contact.action_company_contacts", type="action",
                                   string="Contacts", icon="users", count="contact_count",
                                   invisible="not is_company"),
                ),
                ui.group(
                    ui.group(
                        ui.field("is_company"),
                        ui.field("name", placeholder="Name"),
                        ui.field("parent_id", placeholder="Company", widget="many2one_avatar",
                                 options={"image": "image"},
                                 domain="[('is_company', '=', True), ('id', '!=', id)]"),
                        ui.field("root_company_id", invisible="not root_company_id or root_company_id == parent_id"),
                        ui.field("function", invisible="is_company", placeholder="e.g. Sales Director"),
                        ui.field("industry_id", invisible="not is_company"),
                        ui.field("tax_id"),
                        ui.field("tag_ids", widget="many2many_tags", options={"color_field": "color"}),
                        ui.field("erased", invisible="not erased"),
                        name="identity",
                    ),
                    ui.group(
                        ui.field("image", widget="image"),
                        ui.field("email", widget="email"),
                        ui.field("phone", widget="phone"),
                        ui.field("mobile", widget="phone"),
                        ui.field("website", widget="url"),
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
                            ui.kanban(
                                ui.div(
                                    ui.field("image", widget="image", options={"size": 48}),
                                    ui.div(
                                        ui.div(ui.field("name"), class_="md-card-title"),
                                        ui.field("function", invisible="not function"),
                                        ui.field("email", invisible="not email"),
                                        ui.field("phone", invisible="not phone"),
                                        class_="md-card-body",
                                    ),
                                    class_="md-card-row",
                                ),
                            ),
                            ui.list(ui.field("name"), ui.field("function"), ui.field("email"),
                                    ui.field("phone")),
                            mode="kanban,list",
                            nolabel=True,
                            context="{'default_is_company': False}",
                        ),
                        name="contacts",
                        invisible="not is_company",
                    ),
                    ui.page(
                        "Addresses",
                        ui.field(
                            "address_ids",
                            ui.kanban(
                                ui.div(ui.field("type"), class_="md-card-title"),
                                ui.field("name", invisible="not name"),
                                ui.field("street", invisible="not street"),
                                ui.div(ui.field("zip", invisible="not zip"),
                                       ui.field("city", invisible="not city"),
                                       ui.field("country_id", invisible="not country_id"),
                                       class_="md-card-meta"),
                                ui.field("phone", invisible="not phone"),
                            ),
                            ui.list(ui.field("type"), ui.field("name"), ui.field("street"),
                                    ui.field("zip"), ui.field("city"), ui.field("country_id"),
                                    ui.field("phone"), ui.custom_fields(), editable="bottom"),
                            mode="kanban,list",
                            nolabel=True,
                        ),
                        name="addresses",
                    ),
                    ui.page(
                        "Bank accounts",
                        ui.field(
                            "bank_ids",
                            ui.list(ui.field("acc_number"), ui.field("bank_name"),
                                    ui.field("bic"), ui.field("holder_name"), ui.custom_fields(), editable="bottom"),
                            nolabel=True,
                        ),
                        name="bank_accounts",
                    ),
                    ui.page(
                        "Subsidiaries",
                        ui.field("subsidiary_ids", ui.list(ui.field("name"), ui.field("city")),
                                 nolabel=True, readonly=True),
                        name="subsidiaries",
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
            ui.field("industry_id"),
            ui.field("tax_id"),
            ui.custom_fields(),
            ui.filter("companies", "Companies", domain=[("is_company", "=", True)]),
            ui.filter("people", "People", domain=[("is_company", "=", False)]),
            ui.separator(),
            ui.filter("archived", "Archived", domain=[("active", "=", False)]),
            ui.group_by("parent_id", "Company"),
            ui.group_by("country_id"),
            ui.group_by("industry_id"),
            ui.group_by("is_company", "Company or person"),
        )  # fmt: skip


def _clean(vals: dict[str, Any]) -> dict[str, Any]:
    """Tax ids are stored compact (upper case, no separators)."""
    if vals.get("tax_id"):
        return {**vals, "tax_id": compact(vals["tax_id"])}
    return vals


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
            raise UserError(_("Choose the contact to keep among the contacts to merge."))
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
