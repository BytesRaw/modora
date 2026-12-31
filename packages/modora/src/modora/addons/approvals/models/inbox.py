# SPDX-License-Identifier: Apache-2.0
"""Approving from the inbox, and notices on devices."""

from __future__ import annotations

from typing import Any

from modora import _
from modora.orm import api, models


class MailInboxApproval(models.Model):
    _inherit = "mail.inbox"

    @api.private
    def _buttons(self) -> dict[int, list[dict[str, Any]]]:
        found = super()._buttons()  # type: ignore[misc]
        about = {item.id: item.res_id for item in self
                 if item.kind == "approval" and item.res_model == "approval.request"}  # fmt: skip
        if not about:
            return found
        requests = self.env["approval.request"].sudo().browse(sorted(set(about.values()))).exists()
        waiting = set(requests.filtered("can_decide").ids)
        for item, request in about.items():
            if request in waiting:
                call = {"model": "approval.request", "ids": [request]}
                found[item] = [
                    {**call, "label": _("Approve"), "method": "action_approve", "primary": True},
                    {**call, "label": _("Refuse"), "method": "action_refuse_because",
                     "ask": _("Why not?")},
                ]  # fmt: skip
        return found


class MailDeviceApproval(models.Model):
    _inherit = "mail.device"

    @api.private
    def _push_kinds(self) -> list[tuple[str, str]]:
        return [*super()._push_kinds(), ("approval", _("Approvals you are asked for"))]  # type: ignore[misc]
