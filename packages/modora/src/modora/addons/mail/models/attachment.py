# SPDX-License-Identifier: Apache-2.0
"""Files that went by email stay with the message: its readers have them."""

from __future__ import annotations

from typing import Any

from modora import _
from modora.exceptions import UserError
from modora.orm import api, models


class SysAttachmentMail(models.Model):
    _inherit = "sys.attachment"

    @api.private
    def _in_emails(self) -> Any:
        """Those of ``self`` that were sent or received with an email, or are about to be."""
        if not self:
            return self
        messages = self.env(su=True)["mail.message"].search(
            [("attachment_ids", "in", self.ids), "|", ("message_type", "=", "email"),
             ("email_state", "in", ["outgoing", "sent"])]
        )  # fmt: skip
        found = set(messages.mapped("attachment_ids").ids)
        return self.filtered(lambda file: file.id in found)

    def unlink(self) -> bool:
        if not self.env.su and self._in_emails():
            raise UserError(_("This file was sent by email and stays with its message."))
        return super().unlink()
