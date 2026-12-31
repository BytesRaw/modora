# SPDX-License-Identifier: Apache-2.0
"""Users and groups.

A group may *imply* other groups (``implied_ids``): members of an administrator group are
members of the user group too. Access rules and field ``groups=`` see a user's groups with every
implied group added (:meth:`AuthUser._effective_group_ids`).

``create`` and ``write`` accept a ``password`` value: it is hashed with Argon2id into the
private field ``password_hash`` and never stored or returned in clear. Setting a password ends
the user's other sessions.

Users who may not write ``auth.user`` still edit their own preferences (:data:`SELF_WRITEABLE`)
through :meth:`AuthUser.update_preferences`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from modora import _, ui, view
from modora.addons.base.models.sys_access import access_changed, shared
from modora.addons.base.models.sys_audit import audit
from modora.exceptions import AccessError, UserError, ValidationError
from modora.orm import api, fields, models
from modora.orm.commands import Command
from modora.tools import passwords

#: Fields of their own user record that users may change (the profile in the web client).
SELF_WRITEABLE = frozenset({"name", "email", "lang", "tz", "theme", "glass"})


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

    # memberships and implied groups decide access: the access snapshot must reload
    def create(self, vals_list: Any) -> Any:
        groups = super().create(vals_list)
        access_changed(self.env)
        audit(self.env, *(
            {"event": "group", "model": self._name, "res_id": group.id,
             "description": f"Created group {group.full_name!r}"}
            for group in groups
        ))  # fmt: skip
        return groups

    def write(self, vals: Mapping[str, Any]) -> bool:
        if "implied_ids" not in vals and "user_ids" not in vals:
            return super().write(vals)
        access_changed(self.env)
        groups = self.sudo()
        before = {g.id: (set(g.user_ids.ids), set(g.implied_ids.ids)) for g in groups}
        result = super().write(vals)
        access_changed(self.env)  # again: checking the rights to write read the old state
        rows = []
        for group in groups:
            users, implied = before[group.id]
            change = _difference(self.env, "auth.user", users, set(group.user_ids.ids))
            change |= {
                f"implied_{key}": value
                for key, value in _difference(
                    self.env, "auth.group", implied, set(group.implied_ids.ids)
                ).items()
            }
            if change:
                rows.append({"event": "group", "model": self._name, "res_id": group.id,
                             "description": f"Changed group {group.full_name!r}",
                             "values": change})  # fmt: skip
        audit(self.env, *rows)
        return result

    def unlink(self) -> bool:
        rows = self.env["sys.custom_field"].sudo().search([("group_ids", "in", self.ids)])
        if rows:  # without the group, everyone would see them
            raise UserError(
                _(
                    "The fields {fields} are visible to this group only. Change them first.",
                    fields=", ".join(rows.mapped("string")),
                )
            )
        access_changed(self.env)
        audit(self.env, *(
            {"event": "group", "model": self._name, "res_id": group.id,
             "description": f"Deleted group {group.full_name!r}"}
            for group in self.sudo()
        ))  # fmt: skip
        result = super().unlink()
        access_changed(self.env)
        return result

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
                    raise ValidationError(
                        _("Group {full_name} implies itself.", full_name=group.full_name)
                    )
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

    @view(id="group_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("name"), ui.field("category"), ui.field("comment"))

    @view(id="group_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(ui.field("name"), ui.field("category"), ui.field("comment"), name="main"),
                ui.notebook(
                    ui.page("Users", ui.field("user_ids", widget="many2many_tags"), name="users"),
                    ui.page("Inherited groups", ui.field("implied_ids", widget="many2many_tags"),
                            name="implied"),
                ),
            )
        )  # fmt: skip

    @view(id="group_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(ui.field("name"), ui.field("category"), ui.group_by("category"))


#: Fields of a user that decide what it may see and do.
_ACCESS_FIELDS = frozenset({"group_ids", "company_ids", "active"})
#: Fields of a user that authenticated requests carry (see ``sys_session.Credential``).
_CREDENTIAL_FIELDS = frozenset({"active", "lang", "tz", "company_id"})


def _credentials_changed(env: Any) -> None:
    if "sys.session" in env.registry:
        from modora.addons.base.models.sys_session import credentials_changed

        credentials_changed(env)


def _difference(env: Any, model: str, old: set[int], new: set[int]) -> dict[str, list[str]]:
    """``{"added": [names], "removed": [names]}`` between two sets of ids (empty: no change)."""
    if old == new:
        return {}
    records = env[model].sudo().with_context(active_test=False)
    added, removed = records.browse(sorted(new - old)), records.browse(sorted(old - new))
    name = "full_name" if model == "auth.group" else "display_name"
    change = {"added": added.mapped(name), "removed": removed.mapped(name)}
    return {key: value for key, value in change.items() if value}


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
    _audit = True

    name = fields.Char(required=True)
    login = fields.Char(required=True, index=True)
    email = fields.Char()
    active = fields.Boolean(default=True)
    lang = fields.Char(default="en_US", help="Language code of an active sys.lang record.")
    tz = fields.Char(
        string="Timezone",
        help="IANA timezone, e.g. Europe/Paris. Empty: that of the browser the user signs in "
        "with next; UTC until then.",
    )
    theme = fields.Selection(
        [("system", "System"), ("light", "Light"), ("dark", "Dark")],
        default="system",
        help="Colour scheme of the web client; System follows the device setting.",
    )
    glass = fields.Selection(
        [("clear", "Clear"), ("tinted", "Tinted")],
        default="clear",
        help="How much of the background shows through the web client's floating bars and panels.",
    )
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
    password_hash = fields.Char(private=True, copy=False)

    _login_unique = models.UniqueIndex("login", message="Another user already has this login.")

    @api.constrains("company_id", "company_ids")
    def _check_company(self) -> None:
        for user in self:
            if user.company_id and user.company_id not in user.company_ids:
                raise ValidationError(
                    _(
                        "User {user}: the default company must be one of the allowed companies.",
                        user=user.name,
                    )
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
                raise ValidationError(
                    _("User {user}: language {lang} is not active.", user=user.name, lang=user.lang)
                )

    @api.constrains("tz")
    def _check_tz(self) -> None:
        from zoneinfo import available_timezones

        zones: set[str] | None = None
        for user in self:
            if user.tz and user.tz != "UTC":
                zones = zones if zones is not None else available_timezones()
                if user.tz not in zones:
                    raise ValidationError(
                        _("User {user}: unknown timezone {tz!r}.", user=user.name, tz=user.tz)
                    )

    @api.private
    def _effective_group_ids(self) -> set[int]:
        """Ids of the user's groups, with every implied group."""
        self.ensure_one()
        return self.group_ids._with_implied()

    @api.private
    def has_group(self, xml_id: str) -> bool:
        """Whether the user is a member (directly or through implied groups) of a group."""
        self.ensure_one()
        access = self.env["sys.access"].sudo()
        return access._group_id(xml_id) in access._groups_of_users(self.ids)[self.id]

    @api.private
    def _companies_of(self, uid: int) -> frozenset[int]:
        """The companies user ``uid`` may choose, which every request asks: kept until the
        access stamp changes."""

        def load() -> frozenset[int]:
            return frozenset(self.sudo().browse(uid).company_ids.ids)

        return shared(self.env, f"auth.user.companies.{uid}", load)

    # ------------------------------------------------------------ passwords
    def create(self, vals_list: Any) -> Any:
        secrets = [vals.get("password") for vals in vals_list]
        if any(secrets):
            vals_list = [{k: v for k, v in vals.items() if k != "password"} for vals in vals_list]
        users = super().create(vals_list)
        access_changed(self.env)
        for user, secret in zip(users, secrets, strict=True):
            if secret:
                user._set_password(secret)
        return users

    def write(self, vals: Mapping[str, Any]) -> bool:
        if not _ACCESS_FIELDS.isdisjoint(vals):
            access_changed(self.env)
        if not _CREDENTIAL_FIELDS.isdisjoint(vals):
            _credentials_changed(self.env)
        groups_before = (
            {user.id: set(user.group_ids.ids) for user in self.sudo()}
            if "group_ids" in vals
            else None
        )
        if "password" not in vals:
            result = super().write(vals)
        else:
            others = {k: v for k, v in vals.items() if k != "password"}
            self.check_access("write")
            result = super().write(others) if others else True
            self._set_password(vals["password"])
        if not _ACCESS_FIELDS.isdisjoint(vals):
            access_changed(self.env)  # again: checking the rights to write read the old state
        if "company_ids" in vals and "sys.session" in self.env.registry:
            self._companies_changed()
        if groups_before is not None:
            rows = []
            for user in self.sudo():
                change = _difference(
                    self.env, "auth.group", groups_before[user.id], set(user.group_ids.ids)
                )
                if change:
                    rows.append({"event": "group", "model": self._name, "res_id": user.id,
                                 "description": f"Changed the groups of {user.login}",
                                 "values": change})  # fmt: skip
            audit(self.env, *rows)
        return result

    @api.private
    def _companies_changed(self) -> None:
        """The companies of the users changed: their open pages read them again. Sessions keep
        the companies chosen in the client: drop the choices that include one the user may no
        longer use."""
        self.env["sys.bus"].sudo()._send_many(
            [(f"user:{uid}", "session/companies", {}) for uid in self.ids]
        )
        sessions = self.env["sys.session"].sudo().search([("user_id", "in", self.ids)])
        for session in sessions:
            context = dict(session.context or {})
            chosen = context.get("allowed_company_ids")
            if chosen and not set(chosen) <= set(session.user_id.company_ids.ids):
                context.pop("allowed_company_ids")
                session.write({"context": context})

    def unlink(self) -> bool:
        _credentials_changed(self.env)  # their sessions and keys go with them
        return super().unlink()

    @api.private
    def _set_password(self, password: str | None, keep_sessions: list[int] | None = None) -> None:
        """Store the hash of ``password`` (``None``/``False``: no password, so no login) and end
        the users' sessions except ``keep_sessions``. One hash per user (each is salted)."""
        if password is not None and password is not False and not isinstance(password, str):
            raise ValidationError(_("A password must be text."))
        for user in self:
            hashed = passwords.hash_password(password) if password else None
            user.sudo().write({"password_hash": hashed})
        audit(self.env, *(
            {"event": "password", "model": self._name, "res_id": user.id,
             "description": f"{'Set' if password else 'Removed'} the password of {user.login}"}
            for user in self.sudo()
        ))  # fmt: skip
        if "sys.session" in self.env:
            self.env["sys.session"]._revoke(self.ids, keep=keep_sessions)

    @api.private
    def _authenticate(self, login: str, password: str) -> int:
        """The id of the active user with ``login`` and ``password``; raises
        :class:`AccessError` otherwise (with the same message and timing for both cases)."""
        user = self.sudo().search_fetch([("login", "=", login)], ["password_hash"], limit=1)
        valid, new_hash = passwords.verify(user.password_hash if user else None, password)
        if not (user and valid):
            raise AccessError(_("Wrong login or password."))
        if new_hash:
            user.sudo().write({"password_hash": new_hash})
        return user.id

    @api.private
    def _self_writeable(self) -> frozenset[str]:
        """Fields users change on their own record (:data:`SELF_WRITEABLE`; modules add
        their preferences by overriding this)."""
        return SELF_WRITEABLE

    @api.private
    def _session_values(self) -> dict[str, Any]:
        """What modules add to the session info the client starts with (JSON values)."""
        self.ensure_one()
        return {}

    @api.model
    @api.tool(confirm=True, listed=True)
    def update_preferences(self, values: Mapping[str, Any]) -> bool:
        """Change the current user's own preferences (only :data:`SELF_WRITEABLE` fields), also
        when the user may not write users."""
        if not isinstance(values, Mapping):
            raise ValidationError(_("Preferences must be an object."))
        refused = sorted(set(values) - self._self_writeable())
        if refused:
            raise AccessError(
                _("You cannot change {refused} of your user.", refused=", ".join(refused))
            )
        if values:
            self.env.user.sudo().write(dict(values))
        return True

    @api.model
    def change_password(self, old_password: str, new_password: str) -> bool:
        """Change the current user's password; other sessions of the user end."""
        user = self.env.user
        self._authenticate(user.login, old_password)
        if not new_password or not isinstance(new_password, str):
            raise ValidationError(_("The new password cannot be empty."))
        keep = self.env.context.get("session_id")
        user._set_password(new_password, keep_sessions=[keep] if keep else None)
        return True

    @view(id="user_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("name"), ui.field("login"), ui.field("email"), ui.field("company_id"),
            default_order="name",
        )  # fmt: skip

    @view(id="user_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(
                ui.button("action_invite", string="Send invitation"),
                ui.button("action_totp_reset", string="Turn off two-factor sign-in",
                          invisible="not totp_enabled"),
            ),
            ui.sheet(
                ui.group(
                    ui.group(ui.field("name"), ui.field("login"), ui.field("email"),
                             ui.field("totp_enabled", readonly=True), name="identity"),
                    ui.group(ui.field("company_id"), ui.field("lang"), ui.field("tz"),
                             ui.field("theme"), ui.field("glass"), ui.field("active"), name="preferences"),
                ),
                ui.notebook(
                    ui.page("Access rights",
                            ui.group(ui.field("group_ids", widget="many2many_tags"), name="groups"),
                            name="access"),
                    ui.page("Companies",
                            ui.group(ui.field("company_ids", widget="many2many_tags"),
                                     name="companies"),
                            name="companies"),
                    ui.page("Passkeys",
                            ui.field("passkey_ids", ui.list(ui.field("name"),
                                                            ui.field("last_used"),
                                                            editable="bottom"),
                                     nolabel=True),
                            name="passkeys"),
                ),
            ),
        )  # fmt: skip

    @view(id="user_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field(
                "name", filter_domain="['|', ('name', 'ilike', self), ('login', 'ilike', self)]"
            ),
            ui.field("email"),
            ui.filter("archived", "Archived", domain=[("active", "=", False)]),
            ui.group_by("company_id"),
        )
