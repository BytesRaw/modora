# SPDX-License-Identifier: Apache-2.0
# pyright: reportAttributeAccessIssue=false
"""Devices are told of what begins soon."""

from __future__ import annotations

from modora import _
from modora.orm import api, models


class MailDeviceAgenda(models.Model):
    _inherit = "mail.device"

    @api.private
    def _push_kinds(self) -> list[tuple[str, str]]:
        return [*super()._push_kinds(), ("reminder", _("Reminders of meetings"))]
