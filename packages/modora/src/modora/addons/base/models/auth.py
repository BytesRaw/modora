# SPDX-License-Identifier: Apache-2.0
"""Users and groups.

A group may *imply* other groups (``implied_ids``): members of an administrator group are
members of the user group too. Access rules and field ``groups=`` see a user's groups with every
implied group added (:meth:`AuthUser._effective_group_ids`).
"""

from __future__ import annotations

from typing import Any

from modora.exceptions import ValidationError
from modora.orm import api, fields, models
from modora.orm.commands import Command


class AuthGroup(models.Model):
    _name = "auth.group"
    _description = "User Group"
    _order = "category, name, id"

    name = fields.Char(required=True)
    category = fields.Char(help="Groups of one category are shown together, e.g. 'Sales'.")
    full_name = fields.Char(compute="_compute_full_name", string="Group name")
    comment = fields.Text()
    user_ids = fields.Many2many("auth.user", string="Users")
    implied_ids = fields.Many2many(
        "auth.group",
        relation="auth_group_implied_rel",
        column1="group_id",
        column2="implied_id",
        string="Implied groups",
        help="Members of this group are members of these groups too.",
    )

    @api.depends("name", "category")
    def _compute_full_name(self) -> None:
        for group in self:
            group.full_name = (
                f"{group.category} / {group.name}" if group.category else (group.name or "")
            )

    @api.constrains("implied_ids")
    def _check_implied_cycle(self) -> None:
        for group in self:
            seen: set[int] = set()
            todo = group.implied_ids
            while todo:
                if group.id in todo.ids:
                    raise ValidationError(f"Group {group.full_name} implies itself.")
                new = todo.filtered(lambda g, seen=seen: g.id not in seen)
                seen.update(new.ids)
                todo = new.mapped("implied_ids")

    @api.private
    def _with_implied(self) -> set[int]:
        """Ids of these groups and every group they imply (one query per level)."""
        result: set[int] = set(self.ids)
        todo = self
        while todo:
            implied = todo.mapped("implied_ids")
            todo = implied.filtered(lambda g: g.id not in result)
            result.update(todo.ids)
        return result


def _default_company(model: Any) -> Any:
    company = model.env.company
    return company.id if company else None


def _default_companies(model: Any) -> Any:
    company = model.env.company
    return [Command.set(company.ids)] if company else []


class AuthUser(models.Model):
    _name = "auth.user"
    _description = "User"
    _order = "name, login, id"

    name = fields.Char(required=True)
    login = fields.Char(required=True, index=True)
    email = fields.Char()
    active = fields.Boolean(default=True)
    lang = fields.Char(default="en_US", help="Language code of an active sys.lang record.")
    tz = fields.Char(string="Timezone", default="UTC", help="IANA timezone, e.g. Europe/Paris.")
    group_ids = fields.Many2many("auth.group", string="Groups")
    company_id = fields.Many2one(
        "org.company",
        string="Company",
        default=_default_company,
        ondelete="restrict",
        help="The company the user works in by default.",
    )
    company_ids = fields.Many2many(
        "org.company",
        string="Allowed companies",
        default=_default_companies,
        help="Companies whose records the user may work with.",
    )

    _login_unique = models.UniqueIndex("login", message="Another user already has this login.")

    @api.constrains("company_id", "company_ids")
    def _check_company(self) -> None:
        for user in self:
            if user.company_id and user.company_id not in user.company_ids:
                raise ValidationError(
                    f"User {user.name}: the default company must be one of the allowed companies."
                )

    @api.constrains("lang")
    def _check_lang(self) -> None:
        if "sys.lang" not in self.env:
            return
        codes = self.env["sys.lang"]._active_codes()
        if not codes:  # no language loaded yet (bare registries)
            return
        for user in self:
            if user.lang and user.lang not in codes:
                raise ValidationError(f"User {user.name}: language {user.lang} is not active.")

    @api.constrains("tz")
    def _check_tz(self) -> None:
        from zoneinfo import available_timezones

        zones: set[str] | None = None
        for user in self:
            if user.tz and user.tz != "UTC":
                zones = zones if zones is not None else available_timezones()
                if user.tz not in zones:
                    raise ValidationError(f"User {user.name}: unknown timezone {user.tz!r}.")

    @api.private
    def _effective_group_ids(self) -> set[int]:
        """Ids of the user's groups, with every implied group."""
        self.ensure_one()
        return self.group_ids._with_implied()

    @api.private
    def has_group(self, xml_id: str) -> bool:
        """Whether the user is a member (directly or through implied groups) of a group."""
        self.ensure_one()
        group = self.env.ref(xml_id, raise_if_not_found=False)
        return bool(group) and group.id in self.sudo()._effective_group_ids()
