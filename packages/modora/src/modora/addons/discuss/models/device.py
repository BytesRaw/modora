# SPDX-License-Identifier: Apache-2.0
# pyright: reportAttributeAccessIssue=false
"""Direct messages and calls on the devices of a user."""

from __future__ import annotations

from modora import _
from modora.orm import api, models


class MailDeviceDiscuss(models.Model):
    _inherit = "mail.device"

    @api.private
    def _push_kinds(self) -> list[tuple[str, str]]:
        return [*super()._push_kinds(), ("direct", _("Direct messages")), ("call", _("Calls"))]
