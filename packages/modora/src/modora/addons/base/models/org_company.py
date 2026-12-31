# SPDX-License-Identifier: Apache-2.0
"""Companies: the legal entities a database works for (one or many)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from modora import _, ui, view
from modora.addons.base.models.sys_access import access_changed
from modora.exceptions import ValidationError
from modora.orm import SUPERUSER_ID, Command, api, fields, models

LAYOUTS = [("classic", "Classic: logo and address"), ("band", "Band in your colour"),
           ("plain", "Plain: for paper with a letterhead")]  # fmt: skip


class OrgCompany(models.Model):
    _name = "org.company"
    _description = "Company"
    _custom_fields = True
    _order = "sequence, name, id"
    _audit = True

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=10)
    parent_id = fields.Many2one("org.company", string="Parent company", ondelete="restrict")
    child_ids = fields.One2many("org.company", "parent_id", string="Branches")
    email = fields.Char()
    phone = fields.Char()
    website = fields.Char()
    company_registry = fields.Char(string="Company registry")
    logo = fields.Binary(attachment=True)
    user_ids = fields.Many2many("auth.user", string="Users",
                                help="Who may work in the company.")  # fmt: skip
    document_layout = fields.Selection(LAYOUTS, string="Layout", default="classic", required=True,
                                       help="Of quotations, invoices and other printed "
                                            "documents.")  # fmt: skip
    document_color = fields.Char(string="Colour", size=7, help="As #1F3A5F. Empty: dark blue.")
    document_footer = fields.Text(string="Footer", help="At the end of every page: bank, "
                                                        "registration, tax number.")  # fmt: skip
    schedule_id = fields.Many2one("org.schedule", string="Working schedule",
                                  help="Working hours for deadlines and service levels.")  # fmt: skip

    _name_unique = models.UniqueIndex("name", message="Another company already has this name.")

    # which companies a user may choose is kept between requests (``auth.user._companies_of``)
    def create(self, vals_list: Any) -> Any:
        companies = super().create(vals_list)
        uid = self.env.uid
        if uid and uid != SUPERUSER_ID:  # whoever adds a company works in it too
            companies.sudo().write({"user_ids": [Command.link(uid)]})
        companies.sudo().mapped("user_ids")._companies_changed()
        access_changed(self.env)
        return companies

    def write(self, vals: Mapping[str, Any]) -> bool:
        before = {c.id: c.user_ids for c in self.sudo()} if "user_ids" in vals else {}
        result = super().write(vals)
        if "active" in vals or "user_ids" in vals:
            access_changed(self.env)
        if before:
            changed = self.env["auth.user"].sudo()
            for company in self.sudo():
                old, new = before[company.id], company.user_ids
                changed |= (old - new) | (new - old)
            changed._check_company()  # nobody loses the company they work in by default
            changed._companies_changed()
        return result

    def unlink(self) -> bool:
        result = super().unlink()
        access_changed(self.env)
        return result

    @api.constrains("document_color")
    def _check_document_color(self) -> None:
        for company in self:
            color = company.document_color
            if color and not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
                raise ValidationError(_("{color} is not a colour. Write it as #1F3A5F.",
                                        color=color))  # fmt: skip

    @api.constrains("parent_id")
    def _check_parent(self) -> None:
        for company in self:
            parent = company.parent_id
            seen = {company.id}
            while parent:
                if parent.id in seen:
                    raise ValidationError(
                        _("Company {company} cannot be its own parent.", company=company.name)
                    )
                seen.add(parent.id)
                parent = parent.parent_id

    @view(id="company_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("sequence", widget="handle"), ui.field("name"), ui.field("parent_id"),
            ui.field("email"), ui.field("phone"), ui.custom_fields(),
        )  # fmt: skip

    @view(id="company_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("name"), ui.field("parent_id"), ui.field("company_registry"),
                             ui.field("schedule_id"), ui.custom_fields(), name="main"),
                    ui.group(ui.field("logo", widget="image"), ui.field("email"),
                             ui.field("phone"), ui.field("website"), name="contact"),
                ),
                ui.notebook(
                    ui.page("Branches",
                            ui.field("child_ids", ui.list(ui.field("name"), ui.field("email")),
                                     nolabel=True),
                            name="branches"),
                    ui.page("Documents",
                            ui.group(
                                ui.group(ui.field("document_layout"),
                                         ui.field("document_color", placeholder="#1F3A5F"),
                                         name="layout"),
                                ui.group(ui.field("document_footer"), name="footer"),
                            ), name="documents"),
                    ui.page("Users",
                            ui.group(ui.field("user_ids", widget="many2many_tags"), name="users"),
                            name="users"),
                ),
            )
        )  # fmt: skip

    @view(id="company_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name"), ui.field("email"), ui.group_by("parent_id"), ui.custom_fields()
        )
