# SPDX-License-Identifier: Apache-2.0
# pyright: reportAttributeAccessIssue=false
"""A message that mentions ``@Ora`` in a room is a question to it."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from modora.orm import api, models


class DiscussRoom(models.Model):
    _inherit = "discuss.room"

    @api.private
    def _ora(self) -> Any:
        """Ora's user (as superuser) when the current user may ask it, else an empty one."""
        ora = self.env.ref("ai.user_ora", raise_if_not_found=False)
        if not ora or not self.env.user.has_group("ai.group_user"):
            return self.env["auth.user"]
        return ora.sudo()

    @api.readonly
    def can_mention(self, search: str = "", limit: int = 6) -> list[dict[str, Any]]:
        """The room's members, and Ora."""
        found = super().can_mention(search, limit)
        ora = self._ora()
        if ora and ora.name.lower().startswith((search or "").strip().lower()):
            found = [*found[: max(limit - 1, 0)], {"id": ora.id, "name": ora.name}]
        return found

    def post(
        self,
        text: str = "",
        attachment_ids: Sequence[int] | None = None,
        reply_to: int | None = None,
        mention_ids: Sequence[int] | None = None,
        everyone: bool = False,
        records: Sequence[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Post what the user typed; with ``@Ora`` in it, Ora answers in the room."""
        message = super().post(
            text=text, attachment_ids=attachment_ids, reply_to=reply_to, mention_ids=mention_ids,
            everyone=everyone, records=records,
        )  # fmt: skip
        ora = self._ora()
        if ora and self.env["ai.chat"]._mentions_ora(text):
            self.env["ai.chat"]._ask_in_room(self, message["id"], text)
        return message

    @api.private
    def _mentioned(self, user_ids: Iterable[int]) -> tuple[list[int], dict[int, str]]:
        """Ora's name is marked in the text, but it gets no inbox item."""
        mentioned, names = super()._mentioned(user_ids)
        ora = self.env.ref("ai.user_ora", raise_if_not_found=False)
        return (mentioned, {**names, ora.id: ora.sudo().name}) if ora else (mentioned, names)


class DiscussMessage(models.Model):
    _inherit = "discuss.message"

    @api.private
    def _payload(self) -> list[dict[str, Any]]:
        """Ora's messages say so (``author.bot``), whatever another user calls themselves."""
        rows = super()._payload()
        ora = self.env.ref("ai.user_ora", raise_if_not_found=False)
        for row in rows:
            if ora and row["author"] and row["author"]["id"] == ora.id:
                row["author"] = {**row["author"], "bot": True}
        return rows
