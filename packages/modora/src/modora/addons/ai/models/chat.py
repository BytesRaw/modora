# SPDX-License-Identifier: Apache-2.0
"""Chats with Ora: each belongs to one user and only that user sees it (administrators
included)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import sqlalchemy as sa

from modora import ui, view
from modora.addons.base.models.sys_privacy import scrub
from modora.ai import Message, Request
from modora.exceptions import AccessError, UserError
from modora.orm import api, fields, models

ROLES = [("user", "User"), ("assistant", "Ora"), ("tool", "Tool")]
#: Longest question sent in one message.
MAX_TEXT = 20_000
SYSTEM = (
    "You are {name}, the assistant of a business application. Answer briefly and precisely. "
    "You act with the rights of the user you talk to, and never claim to have done something "
    "you did not do."
)


class AiChat(models.Model):
    _name = "ai.chat"
    _description = "Chat with Ora"
    _order = "last_date desc, id desc"

    name = fields.Char(required=True, default="New chat")
    user_id = fields.Many2one("auth.user", string="User", required=True, ondelete="cascade",
                              index=True, default=lambda self: self.env.uid, readonly=True)  # fmt: skip
    company_id = fields.Many2one("org.company", string="Company", ondelete="cascade",
                                 default=lambda self: self.env.company)  # fmt: skip
    llm_id = fields.Many2one("ai.llm", string="Model", ondelete="set null",
                             help="Empty: the default model of the assistant.")  # fmt: skip
    message_ids = fields.One2many("ai.chat.message", "chat_id", string="Messages")
    last_date = fields.Datetime("Last message", default=lambda self: fields.Datetime.now())
    context = fields.Json(help="What the user had open: action, model and record ids.")

    def create(self, vals_list: Any) -> Any:
        for vals in vals_list:
            if not self.env.su:
                vals["user_id"] = self.env.uid  # a chat is always its creator's
        return super().create(vals_list)

    def write(self, vals: dict[str, Any]) -> bool:
        if "user_id" in vals and not self.env.su:
            raise AccessError("A chat cannot be handed to another user.")
        return super().write(vals)

    # ------------------------------------------------------------ talking
    def send(self, text: str) -> dict[str, Any]:
        """Ask Ora ``text`` in this chat and return its answer (``{"answer", "message_id"}``).
        Raises a :class:`UserError` when a budget is used up."""
        self.ensure_one()
        self.check_access("write")
        if not self.env.user.has_group("ai.group_user"):
            raise AccessError("You may not use the assistant.")
        text = (text or "").strip()
        if not text:
            raise UserError("Write a question first.")
        if len(text) > MAX_TEXT:
            raise UserError(f"Questions are limited to {MAX_TEXT:,} characters.")
        llm = self.llm_id or self.env["ai.llm"]._for_purpose("agent")
        history = [
            Message.user(m.content) if m.role == "user" else Message.assistant(m.content)
            for m in self.message_ids
            if m.role in ("user", "assistant") and m.content
        ]
        messages = self.env["ai.chat.message"]
        messages.create({"chat_id": self.id, "role": "user", "content": text})
        request = Request(llm.sudo().model_id, [*history, Message.user(text)],
                          system=SYSTEM.format(name=self._ora_name()))  # fmt: skip
        response = llm._complete(request, purpose="agent", chat=self)
        answer = response.message.text
        message = messages.create({"chat_id": self.id, "role": "assistant", "content": answer})
        values: dict[str, Any] = {"last_date": fields.Datetime.now()}
        if self.name == "New chat":
            values["name"] = text.splitlines()[0][:60]
        self.write(values)
        return {"answer": answer, "message_id": message.id}

    @api.model
    @api.private
    def _ora_name(self) -> str:
        ora = self.env.ref("ai.user_ora", raise_if_not_found=False)
        return ora.sudo().name if ora else "Ora"

    # ------------------------------------------------------------ retention and privacy
    @api.model
    @api.private
    def _gc(self) -> int:
        """Delete chats untouched for ``ai.chat_retention_days`` days (not set or 0: keep
        them); returns how many."""
        days = self.env["sys.config"].sudo().get_param("ai.chat_retention_days")
        try:
            keep = int(days or 0)
        except ValueError:
            keep = 0
        if keep <= 0:
            return 0
        limit = fields.Datetime.now() - timedelta(days=keep)
        chats = self.sudo().search([("last_date", "<", limit)])
        chats.unlink()
        return len(chats)

    @api.private
    def _erase_references(self, model_name: str, ids: list[int], texts: list[str]) -> None:
        """Erased contacts: their names and addresses leave every chat (a user's own chats
        went with the user, whose removal comes first)."""
        if model_name != "contact.contact":
            return
        scrub(self.env.cr, self._sa_table, ["name"], texts, sa.true())
        table = self.env["ai.chat.message"]._sa_table
        scrub(self.env.cr, table, ["content"], texts, sa.true())

    @view(id="chat_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("name"), ui.field("llm_id"), ui.field("last_date"))

    @view(id="chat_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(
            ui.group(ui.group(ui.field("name"), ui.field("llm_id"), name="chat"),
                     ui.group(ui.field("last_date"), name="dates")),
            ui.field("message_ids", readonly=True),
        ))  # fmt: skip


class AiChatMessage(models.Model):
    _name = "ai.chat.message"
    _description = "Message of a chat with Ora"
    _order = "id"

    chat_id = fields.Many2one("ai.chat", string="Chat", required=True, ondelete="cascade",
                              index=True)  # fmt: skip
    role = fields.Selection(ROLES, required=True)
    content = fields.Text()
    parts = fields.Json(help="The full message (tool calls, results, documents) for replay.")
    run_id = fields.Many2one("ai.run", string="Run", ondelete="set null")

    @view(id="chat_message_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("role"), ui.field("content"), ui.field("create_date"))
