# SPDX-License-Identifier: Apache-2.0
"""A backup that failed is told to the administrators in their inbox and by email."""

# pyright: reportAttributeAccessIssue=false
from __future__ import annotations

from typing import Any

from modora.orm import api, models


class SysBackup(models.Model):
    _inherit = "sys.backup"

    @api.private
    def _tell(self, users: Any) -> None:
        super()._tell(users)
        self.env["mail.inbox"]._notify(
            {"user_id": user.id, "kind": "warning", "res_model": self._name, "res_id": self.id,
             "record_name": "Backup", "summary": f"The backup failed: {self.error}"}
            for user in users
        )  # fmt: skip
