# SPDX-License-Identifier: Apache-2.0
"""Companies: the legal entities a database works for (one or many)."""

from __future__ import annotations

from typing import Any

from modora import ui, view
from modora.exceptions import ValidationError
from modora.orm import api, fields, models


class OrgCompany(models.Model):
    _name = "org.company"
    _description = "Company"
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
    user_ids = fields.Many2many("auth.user", string="Users")
    schedule_id = fields.Many2one("org.schedule", string="Working schedule",
                                  help="Working hours for deadlines and service levels.")  # fmt: skip

    _name_unique = models.UniqueIndex("name", message="Another company already has this name.")

    @api.constrains("parent_id")
    def _check_parent(self) -> None:
        for company in self:
            parent = company.parent_id
            seen = {company.id}
            while parent:
                if parent.id in seen:
                    raise ValidationError(f"Company {company.name} cannot be its own parent.")
                seen.add(parent.id)
                parent = parent.parent_id

    @view(id="company_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("sequence", widget="handle"), ui.field("name"), ui.field("parent_id"),
            ui.field("email"), ui.field("phone"),
        )  # fmt: skip

    @view(id="company_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("name"), ui.field("parent_id"), ui.field("company_registry"),
                             ui.field("schedule_id"), name="main"),
                    ui.group(ui.field("logo", widget="image"), ui.field("email"),
                             ui.field("phone"), ui.field("website"), name="contact"),
                ),
                ui.notebook(
                    ui.page("Branches",
                            ui.field("child_ids", ui.list(ui.field("name"), ui.field("email")),
                                     nolabel=True),
                            name="branches"),
                ),
            )
        )  # fmt: skip

    @view(id="company_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(ui.field("name"), ui.field("email"), ui.group_by("parent_id"))
