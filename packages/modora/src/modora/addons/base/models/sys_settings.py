# SPDX-License-Identifier: Apache-2.0
"""The Settings page: ``sys.settings``, a transient model addons extend (PLAN P11.8).

Each field declares what it sets, and the settings form shows the current state as defaults:

* ``config_param="mail.smtp_host"``: a ``sys.config`` parameter (the text form of the value;
  an empty value, or zero for numbers, removes the parameter). Parameters whose key names a secret are never sent
  to the client and are kept when saved empty.
* ``implies_group="locale.group_multi_currency"`` (Boolean): internal users get the group
  (``base.group_user`` implies it) while the field is set.
* ``installs_module="contact"`` (Boolean): saving with the field set installs the module,
  after the transaction commits. Clearing it does not uninstall (the Modules app does).

Other fields are ordinary: related fields of the company (``company_id``) with
``readonly=False`` write through. Addons add a section to the form by extending
``base.settings_form`` with a titled group inside its sheet.
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any

from modora import _, ui, view
from modora.addons.base.models.sys_audit import masked
from modora.addons.base.models.sys_backup import DEFAULTS, INTERVALS
from modora.exceptions import AccessError, UserError
from modora.orm import api, fields, models
from modora.orm.commands import Command

_logger = logging.getLogger(__name__)

SECRET = "***"


def _from_text(field: Any, text: str | None) -> Any:
    """The value of ``field`` stored as parameter text ``text``."""
    if text is None or text == "":
        return False
    try:
        match field.type:
            case "boolean":
                return text.strip().lower() in ("1", "true", "yes", "on")
            case "integer":
                return int(text)
            case "float":
                return float(text)
            case "many2one":
                return int(text)
            case "date":
                return date.fromisoformat(text)
            case "datetime":
                return datetime.fromisoformat(text)
    except ValueError:
        _logger.warning("parameter %s: %r is not a %s", field.config_param, text, field.type)
        return False
    return text


def _to_text(field: Any, value: Any) -> str | None:
    """The parameter text of ``value`` (``None`` removes the parameter)."""
    if field.type == "boolean":
        return "True" if value else None
    if value is False or value is None or value == "":
        return None
    if field.type in ("integer", "float") and value == 0:
        return None  # an empty number field: the code's default applies
    if field.type == "many2one":
        return str(value.id if hasattr(value, "id") else value) if value else None
    if isinstance(value, date | datetime):
        return value.isoformat()
    return str(value)


def is_secret(field: Any) -> bool:
    """Whether the setting holds a password or key: it is never shown again."""
    return bool(field.config_param) and masked(field.config_param, "x") == SECRET


class SysSettings(models.TransientModel):
    _name = "sys.settings"
    _description = "Settings"
    _transient_max_hours = 0.5

    company_id = fields.Many2one(
        "org.company",
        required=True,
        default=lambda self: self.env.company,
        ondelete="cascade",
        help="The company whose settings the page edits.",
    )
    web_base_url = fields.Char(
        "Web address",
        config_param="web.base_url",
        help="The public address of the server, used in links sent by email.",
    )
    audit_retention_days = fields.Integer(
        "Audit log retention (days)",
        config_param="audit.retention_days",
        help="Audit events older than this are deleted (default 365).",
    )
    backup_interval = fields.Selection(INTERVALS, "Back up", config_param="backup.interval")
    backup_hour = fields.Selection(
        [(str(hour), f"{hour:02}:00") for hour in range(24)], "At", config_param="backup.hour"
    )
    backup_tz = fields.Char("Time zone", config_param="backup.tz")
    backup_keep = fields.Integer(
        "Keep the last",
        config_param="backup.keep",
        help="Older scheduled backups are removed; those made by hand stay.",
    )
    backup_last = fields.Char("Last backup", readonly=True)
    module_locale = fields.Boolean(
        "Countries and currencies", installs_module="locale",
        help="Countries, states, currencies and exchange rates.",
    )  # fmt: skip
    module_contact = fields.Boolean(
        "Contacts", installs_module="contact", help="People and companies you work with."
    )
    module_mail = fields.Boolean(
        "Email and discussions", installs_module="mail",
        help="Messages, followers, activities and email on records.",
    )  # fmt: skip
    module_agenda = fields.Boolean(
        "Calendar", installs_module="agenda",
        help="Events and meetings, invitations by email and calendar feeds.",
    )  # fmt: skip
    module_ai = fields.Boolean(
        "AI assistant", installs_module="ai",
        help="Ora, an assistant that acts with each user's rights.",
    )  # fmt: skip

    @view(id="settings_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("company_id"), ui.field("web_base_url"),
                             ui.field("audit_retention_days"), name="general_left"),
                    ui.group(ui.field("module_locale"), ui.field("module_contact"),
                             ui.field("module_mail"), ui.field("module_agenda"),
                             ui.field("module_ai"),
                             name="general_apps"),
                    string="General", name="general",
                ),
                ui.group(
                    ui.group(
                        ui.field("backup_interval"),
                        ui.field("backup_hour", invisible="backup_interval in ('never', False)"),
                        ui.field("backup_tz", invisible="backup_interval in ('never', False)"),
                        ui.field("backup_keep", invisible="backup_interval in ('never', False)"),
                        name="backup_left",
                    ),
                    ui.group(
                        ui.field("backup_last"),
                        ui.button("action_back_up", string="Back up now"),
                        name="backup_right",
                    ),
                    string="Backups", name="backup",
                ),
            ),
            string="Settings", settings=True, create=False, delete=False,
        )  # fmt: skip

    # ------------------------------------------------------------ reading
    @api.private
    def _settings_fields(self, names: Any = None) -> list[Any]:
        """The fields of ``names`` (default: all) that declare what they set."""
        return [
            field
            for name, field in self._fields.items()
            if (names is None or name in names)
            and (field.config_param or field.implies_group or field.installs_module)
        ]

    @api.model
    def default_get(self, fields_list: Any) -> dict[str, Any]:
        """Defaults, with the current state of the fields that declare what they set."""
        result = super().default_get(fields_list)
        result.update(self._get_values(fields_list))
        self._backup_values(result, set(fields_list))
        return result

    @api.private
    def _backup_values(self, result: dict[str, Any], names: set[str]) -> None:
        """What holds until somebody chose, in the time zone of who looks."""
        for name, value in DEFAULTS.items():
            field = f"backup_{name}"
            if field not in result or result[field]:
                continue
            if name == "tz":
                value = self.env.user.tz or value
            result[field] = int(value) if name == "keep" else value
        if "backup_last" in names and self.env["sys.backup"]._access_info("read")[0]:
            last = self.env["sys.backup"].search([("state", "!=", "running")], limit=1)
            result["backup_last"] = last._summary() if last else _("None yet")

    @api.private
    def _get_values(self, names: Any) -> dict[str, Any]:
        """The current value of the settings fields of ``names``: one query per kind."""
        wanted = self._settings_fields(set(names))
        result: dict[str, Any] = {}
        su = self.sudo().env
        params = [f for f in wanted if f.config_param]
        if params:
            rows = su["sys.config"].search_read(
                [("key", "in", sorted({f.config_param for f in params}))], ["key", "value"]
            )
            values = {row["key"]: row["value"] for row in rows}
            for field in params:
                text = values.get(field.config_param)
                result[field.name] = False if is_secret(field) else _from_text(field, text)
            self._forget_deleted(params, result)
        groups = [f for f in wanted if f.implies_group]
        if groups:
            user_group = su.ref("base.group_user")
            implied = user_group._with_implied()
            for field in groups:
                group = su.ref(field.implies_group, raise_if_not_found=False)
                result[field.name] = bool(group) and group.id in implied
        modules = [f for f in wanted if f.installs_module]
        if modules:
            rows = su["sys.module"].search_read(
                [("name", "in", sorted({f.installs_module for f in modules})),
                 ("state", "in", ["installed", "to upgrade"])], ["name"],
            )  # fmt: skip
            installed = {row["name"] for row in rows}
            for field in modules:
                result[field.name] = field.installs_module in installed
        return result

    @api.private
    def _forget_deleted(self, params: list[Any], result: dict[str, Any]) -> None:
        """Empty the records of ``result`` that no longer exist: a parameter keeps the id of
        one deleted since (one query per model)."""
        by_model: dict[str, set[int]] = {}
        for field in params:
            if field.type == "many2one" and result[field.name]:
                by_model.setdefault(field.comodel_name, set()).add(result[field.name])
        alive = {
            model: set(self.env(su=True)[model].browse(sorted(ids)).exists().ids)
            for model, ids in by_model.items()
        }
        for field in params:
            chosen = result[field.name] if field.type == "many2one" else False
            if chosen and chosen not in alive[field.comodel_name]:
                result[field.name] = False

    def action_back_up(self) -> dict[str, Any]:
        """Save, and make a backup now; opens the list in which it appears."""
        self.execute()
        self.env["sys.backup"]._queue_run()
        return {"type": "url", "url": "/web/backups", "target": "self"}

    # ------------------------------------------------------------ saving
    def execute(self) -> dict[str, Any] | None:
        """Apply the settings: parameters, implied groups and modules to install. Returns an
        action reloading the client when modules are installed (after the commit)."""
        self.ensure_one()
        if not (self.env.su or self.env.user.has_group("base.group_admin")):
            raise AccessError(_("Only administrators change the settings."))
        self.check_access("write")
        modules = self._set_values()
        if not modules:
            return None
        self._install_after_commit(modules)
        return {"type": "url", "url": "/web/settings", "target": "self"}

    @api.private
    def _set_values(self) -> list[str]:
        """Write parameters and implied groups; returns the modules to install."""
        self.ensure_one()
        su = self.sudo().env
        fields_ = self._settings_fields()
        config = su["sys.config"]
        for field in fields_:
            if not field.config_param:
                continue
            value = self[field.name]
            if is_secret(field) and not value:
                continue  # never shown: an empty field keeps the secret
            config.set_param(field.config_param, _to_text(field, value))
        user_group = su.ref("base.group_user")
        links, unlinks = [], []
        implied = set(user_group.implied_ids.ids)
        for field in fields_:
            if not field.implies_group:
                continue
            group = su.ref(field.implies_group, raise_if_not_found=False)
            if not group:
                raise UserError(
                    _("Group {implies_group} does not exist.", implies_group=field.implies_group)
                )
            if self[field.name] and group.id not in implied:
                links.append(Command.link(group.id))
            elif not self[field.name] and group.id in implied:
                unlinks.append(Command.unlink(group.id))
        if links or unlinks:
            user_group.write({"implied_ids": links + unlinks})
        wanted = [f.installs_module for f in fields_ if f.installs_module and self[f.name]]
        if not wanted:
            return []
        rows = su["sys.module"].search_read(
            [("name", "in", wanted), ("state", "in", ["installed", "to upgrade"])], ["name"]
        )
        installed = {row["name"] for row in rows}
        return [name for name in wanted if name not in installed]

    @api.private
    def _install_after_commit(self, modules: list[str]) -> None:
        """Install ``modules`` once the request's transaction commits (the loader works in a
        transaction of its own)."""
        loader = self.env.registry.loader
        if loader is None:
            raise UserError(
                _("Modules cannot be installed from here: use `modora module install`.")
            )
        unknown = [name for name in modules if name not in loader.addons]
        if unknown:
            raise UserError(_("Module {unknown} is not available.", unknown=", ".join(unknown)))
        names = list(modules)

        def install() -> None:
            try:
                loader.install(names)
            except Exception:
                _logger.exception("installing %s from the settings failed", ", ".join(names))

        self.env.cr.postcommit.add(install)
