# SPDX-License-Identifier: Apache-2.0
"""System parameters: text values by key (``database.uuid``, feature switches, …)."""

from __future__ import annotations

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
