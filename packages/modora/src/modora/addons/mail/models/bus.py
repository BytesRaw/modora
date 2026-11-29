# SPDX-License-Identifier: Apache-2.0
# pyright: reportAttributeAccessIssue=false
"""Bus channels of record threads: readers of a record may follow its thread."""

from __future__ import annotations

from collections.abc import Sequence

from modora.exceptions import AccessError, MissingError
from modora.orm import api, models

PREFIX = "mail.thread:"


class SysBusThreads(models.Model):
    _inherit = "sys.bus"

    @api.private
    def _check_channels(self, channels: Sequence[str]) -> list[str]:
        allowed = super()._check_channels(channels)
        for channel in channels:
            if not channel.startswith(PREFIX) or channel in allowed:
                continue
            model, _, res_id = channel[len(PREFIX) :].rpartition(":")
            if model not in self.env or not res_id.isdigit():
                continue
            record = self.env[model].browse(int(res_id))
            if "message_post" not in type(record).__dict__ and not hasattr(record, "message_fetch"):
                continue
            try:
                record.check_access("read")
                if record.exists():
                    allowed.append(channel)
            except (AccessError, MissingError):
                continue
        return allowed
