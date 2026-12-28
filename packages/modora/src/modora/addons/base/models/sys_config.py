# SPDX-License-Identifier: Apache-2.0
"""System parameters: text values by key (``database.uuid``, feature switches, …)."""

from __future__ import annotations

from typing import Any

from modora import ui, view
from modora.addons.base.models.sys_audit import audit, masked
from modora.orm import api, fields, models


class SysConfig(models.Model):
    _name = "sys.config"
    _description = "System Parameter"
    _order = "key, id"
    _rec_name = "key"

    key = fields.Char(required=True)
    value = fields.Text()

    _key_unique = models.UniqueIndex("key", message="System parameter keys must be unique.")

    @api.private
    def get_param(self, key: str, default: str | None = None) -> str | None:
        """The value of parameter ``key`` (``default`` when it is not set).

        Runs as superuser: callers decide who may see the value. Not callable remotely.
        """
        rows = self.sudo().search_read([("key", "=", key)], ["value"], limit=1)
        if not rows or rows[0]["value"] is None:
            return default
        return rows[0]["value"]

    @api.private
    def set_param(self, key: str, value: str | None) -> str | None:
        """Set parameter ``key`` (``None`` removes it); returns the previous value."""
        params = self.sudo().search([("key", "=", key)], limit=1)
        old = params.value if params else None
        if value is None:
            params.unlink()
        elif params:
            if old != str(value):
                params.write({"value": str(value)})
        else:
            params.create({"key": key, "value": str(value)})
        return old

    def create(self, vals_list: Any) -> Any:
        params = super().create(vals_list)
        params._audit_change("Set", {})
        params._wake_backups()
        return params

    def write(self, vals: Any) -> bool:
        before = {param.id: (param.key, param.value) for param in self.sudo()}
        result = super().write(vals)
        self._audit_change("Changed", before)
        self._wake_backups()
        return result

    @api.private
    def _wake_backups(self) -> None:
        """Their schedule changed: the scheduled action looks when it is needed now."""
        if any((param.key or "").startswith("backup.") for param in self.sudo()):
            self.env["sys.cron"]._wake("sys.backup", "_cron_run")

    def unlink(self) -> bool:
        audit(self.env, *(
            {"event": "setting", "model": self._name, "res_id": param.id,
             "description": f"Removed parameter {param.key}",
             "values": {"key": param.key, "old": masked(param.key, param.value)}}
            for param in self.sudo()
        ))  # fmt: skip
        return super().unlink()

    @api.private
    def _audit_change(self, verb: str, before: dict[int, tuple[str, str | None]]) -> None:
        rows = []
        for param in self.sudo():
            old_key, old = before.get(param.id, (param.key, None))
            if param.id in before and (old_key, old) == (param.key, param.value):
                continue
            rows.append({"event": "setting", "model": self._name, "res_id": param.id,
                         "description": f"{verb} parameter {param.key}",
                         "values": {"key": param.key, "old": masked(old_key, old),
                                    "new": masked(param.key, param.value)}})  # fmt: skip
        audit(self.env, *rows)

    @view(id="config_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("key"), ui.field("value"), default_order="key")

    @view(id="config_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(ui.group(ui.field("key"), ui.field("value"), name="main")))

    @view(id="config_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(ui.field("key"), ui.field("value"))
