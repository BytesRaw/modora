# SPDX-License-Identifier: Apache-2.0
"""Companies: the legal entities a database works for (one or many)."""

from __future__ import annotations

from modora.exceptions import ValidationError
from modora.orm import api, fields, models


class OrgCompany(models.Model):
    _name = "org.company"
    _description = "Company"
    _order = "sequence, name, id"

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
