# SPDX-License-Identifier: Apache-2.0
# pyright: reportAttributeAccessIssue=false
"""``@Ora`` in a chatter: the assistant answers on the record."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from modora.orm import models
from modora.tools.html import html_to_text


class MailThread(models.AbstractModel):
    _inherit = "mail.thread"

    def message_post(
        self,
        body: str = "",
        subject: str | None = None,
        message_type: str = "comment",
        recipient_ids: Sequence[int] | None = None,
        attachment_ids: Sequence[int] | None = None,
        body_html: str | None = None,
        mention_ids: Sequence[int] | None = None,
    ) -> Any:
        """Post on the record: a comment is emailed to its followers, a note stays internal.

        A message that mentions ``@Ora`` (the assistant's name) is also a question to the
        assistant about the record, answered as a note."""
        message_id = super().message_post(
            body=body, subject=subject, message_type=message_type, recipient_ids=recipient_ids,
            attachment_ids=attachment_ids, body_html=body_html, mention_ids=mention_ids,
        )  # fmt: skip
        text = html_to_text(body_html) if body_html is not None else body
        chats = self.env["ai.chat"]
        if chats._mentions_ora(text):
            chats._ask_from_thread(self, text)
        return message_id
