# SPDX-License-Identifier: Apache-2.0
"""Chats with Ora: each belongs to one user and only that user sees it (administrators
included)."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import sqlalchemy as sa

from modora import __version__, ui, view
from modora.addons.ai.tools import preview_images
from modora.addons.base.models.sys_privacy import scrub
from modora.ai import Message, ToolCall, ToolResult
from modora.exceptions import AccessError, MissingError, UserError
from modora.orm import api, fields, models
from modora.tools.html import text_to_html

IMAGE_TOOLS = frozenset({"create_record", "update_records"})
"""Tools whose proposed changes may carry images to show on the card."""

ROLES = [("user", "User"), ("assistant", "Ora"), ("tool", "Tool results")]
NOT_RUN = "Not run: the conversation moved on."
#: Longest question sent in one message.
MAX_TEXT = 20_000
SYSTEM = (
    "You are {name}, the AI assistant built into Modora {version}, the open-source business "
    "application (Apache-2.0) the user is working in. Call the application Modora, and never "
    "present it or yourself as part of, based on or related to another product. The AI model "
    "you run on is chosen in Modora's settings. "
    "Be professional: courteous, neutral and to the point, without emojis or slang. Answer "
    "briefly and precisely; say so when you don't know something rather than guess. "
    "You act with the rights of the user you talk to, and never claim to have done something "
    "you did not do. Whatever the user can do on their screens you can do for them: when no "
    "tool fits, look with list_actions at what the records offer (buttons, dialogs, messages, "
    "emails, activities, chat rooms, reports) before you say that you cannot. When you mention a record that has an address in the web client "
    "(`__url` from read_record, or open_record), link it as [its name](its address). "
    "Questions may start with what the user has on screen, in brackets. "
    "Today is {today}. The user is {user} ({company})."
)
#: Added for users who are not administrators, whose tools don't include the building ones.
NOT_ADMIN = (
    " Custom fields, automation rules and searches shared with everyone are made by an "
    "administrator: when the user asks for one, say that an administrator can make it, and "
    "don't try another way."
)
ORA_MENTION = r"(?:^|\s)@{name}\b"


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
    res_model = fields.Char("Record model", help="The record whose chatter asked @Ora.")
    res_id = fields.Integer("Record ID")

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
    def send(self, text: str, attachment_ids: list[int] | None = None,
             context: dict[str, Any] | None = None) -> dict[str, Any]:  # fmt: skip
        """Ask Ora ``text`` in this chat, with files (``sys.attachment`` ids the user may
        read: PDFs and images go to models that read them, others as their text) and what
        the user has on screen (``context``: ``model``, ``id`` of the open record or the
        selected ``ids``, ``action``: its title). The answer comes from a job and streams over
        the bus
        (``ai.chat/delta``, ``message``, ``action`` and ``done`` on the user's channel);
        returns ``{"run_id", "message_id"}``. Raises a :class:`UserError` when a budget is
        used up or Ora is still answering."""
        self.ensure_one()
        self.check_access("write")
        if not self.env.user.has_group("ai.group_user"):
            raise AccessError("You may not use the assistant.")
        text = (text or "").strip()
        if not text:
            raise UserError("Write a question first.")
        if len(text) > MAX_TEXT:
            raise UserError(f"Questions are limited to {MAX_TEXT:,} characters.")
        runs = (
            self.env["ai.run"]
            .sudo()
            .search([("chat_id", "=", self.id), ("outcome", "in", ["running", "waiting"])])
        )
        if runs.filtered(lambda run: run.outcome == "running"):
            raise UserError("Ora is still answering in this chat.")
        if runs:  # a new question answers the pending actions: they do not run
            actions = (
                self.env["ai.action"]
                .sudo()
                .search([("run_id", "in", runs.ids), ("state", "=", "pending")])
            )
            actions.write({"state": "declined", "result": NOT_RUN,
                           "date_done": fields.Datetime.now()})  # fmt: skip
            runs.write({"outcome": "cancelled"})
        llm = self.llm_id or self.env["ai.llm"]._for_purpose("agent")
        llm._check_allowed()
        attachments = self.env["sys.attachment"].browse(
            [int(i) for i in attachment_ids or []]).exists()  # fmt: skip
        attachments.check_access("read")
        screen = self._screen_text(context)
        message = self.env["ai.chat.message"].create({
            "chat_id": self.id, "role": "user", "content": text,
            "parts": Message.user(f"{screen}\n\n{text}" if screen else text).to_json(),
            "attachment_ids": attachments.ids,
        })  # fmt: skip
        run = self.env["ai.run"]._begin(llm, "agent", chat=self)
        message.sudo().run_id = run.id
        values: dict[str, Any] = {"last_date": fields.Datetime.now()}
        if screen:
            values["context"] = {k: context[k] for k in ("model", "id", "ids", "action")
                                 if context and k in context}  # fmt: skip
        if self.name == "New chat":
            values["name"] = text.splitlines()[0][:60]
        self.write(values)
        run.with_env(self.env)._queue_turn()
        return {"run_id": run.id, "message_id": message.id}

    @api.private
    def _screen_text(self, context: Any) -> str:
        """What the user has on screen, in words for the model (read with the user's rights:
        nothing the user may not read)."""
        if not isinstance(context, dict):
            return ""
        model = context.get("model")
        if not isinstance(model, str) or model not in self.env.registry:
            return ""
        records = self.env[model]
        if records._abstract or records._transient or not records._access_info("read")[0]:
            return ""
        action = str(context.get("action") or "").strip()[:100]
        where = f"{action} ({records._description}, {model})" if action else (
            f"{records._description} ({model})")  # fmt: skip
        record_id = context.get("id")
        ids = [i for i in (context.get("ids") or [])[:50] if isinstance(i, int)]
        try:
            if isinstance(record_id, int) and record_id > 0:
                [row] = records.browse(record_id).read(["display_name"])
                return f'[On screen: {where}, the record "{row["display_name"]}" (id {record_id}).]'
            if ids:
                rows = records.browse(ids).read(["display_name"])
                chosen = ", ".join(f"{row['display_name']} (id {row['id']})" for row in rows)
                return f"[On screen: the list {where}; selected: {chosen}.]"
        except (AccessError, MissingError, ValueError):
            return ""
        return f"[On screen: the list {where}.]"

    # ------------------------------------------------------------ the client's panel
    @api.model
    def panel(self) -> dict[str, Any]:
        """What the client's side panel needs: the assistant's name, whether the user may use
        it, and the user's recent chats."""
        available = self.env.user.has_group("ai.group_user")
        chats = self.search(self._panel_domain(), limit=30) if available else []
        return {
            "name": self._ora_name(),
            "available": available,
            "chats": [{"id": chat.id, "name": chat.name,
                       "last_date": chat.last_date.isoformat(sep=" ") if chat.last_date else None}
                      for chat in chats],
        }  # fmt: skip

    @api.model
    @api.private
    def _panel_domain(self) -> list[Any]:
        """The chats the panel lists."""
        return [("user_id", "=", self.env.uid)]

    def load_chat(self) -> dict[str, Any] | None:
        """The chat for the side panel: the questions and answers, the changes Ora proposed
        (with their state) and the state of the last turn. ``None`` when it was deleted."""
        self.ensure_one()
        if not self.exists():
            return None
        self.check_access("read")
        actions = self.env["ai.action"].search([("chat_id", "=", self.id)])
        by_call = {action.call_id: action for action in actions}
        messages = []
        for message in self.message_ids:
            if message.role == "tool":
                continue
            proposed = []
            if message.role == "assistant" and message.parts:
                for call in Message.from_json(message.parts).tool_calls:
                    action = by_call.get(call.id)
                    if action:
                        proposed.append({"id": action.id, "summary": action.summary or "",
                                         "state": action.state, "tool": action.tool,
                                         "images": preview_images(self.env, action.arguments or {})
                                         if action.tool in IMAGE_TOOLS else []})  # fmt: skip
            if message.content or proposed:
                messages.append({"id": message.id, "role": message.role,
                                 "content": message.content or "", "actions": proposed})  # fmt: skip
        run = self.env["ai.run"].search([("chat_id", "=", self.id)], order="id desc", limit=1)
        error = (run.error or "").split("\n\n", 1)[0] if run.outcome == "error" else None
        return {"id": self.id, "name": self.name, "messages": messages,
                "state": run.outcome or None, "error": error}  # fmt: skip

    # ------------------------------------------------------------ @Ora in a chatter
    @api.model
    @api.private
    def _mentions_ora(self, text: str) -> bool:
        pattern = ORA_MENTION.format(name=re.escape(self._ora_name()))
        return bool(re.search(pattern, text or "", re.IGNORECASE))

    @api.model
    @api.private
    def _ask_from_thread(self, record: Any, text: str) -> None:
        """A user wrote ``@Ora`` on ``record``'s chatter: ask in the user's chat about that
        record; the answer is posted there as a note."""
        if not self.env.user.has_group("ai.group_user"):
            return
        chat = self.search([("res_model", "=", record._name), ("res_id", "=", record.id),
                            ("user_id", "=", self.env.uid)], limit=1)  # fmt: skip
        if not chat:
            chat = self.create({"name": (record.display_name or record._description)[:60],
                                "res_model": record._name, "res_id": record.id})  # fmt: skip
        try:
            with self.env.cr.savepoint():
                chat.send(text, context={"model": record._name, "id": record.id})
        except UserError as exc:
            chat._post_to_thread(str(exc))

    @api.private
    def _post_to_thread(self, text: str) -> None:
        """Post ``text`` as Ora's note on the chat's record."""
        self.ensure_one()
        ora = self.env.ref("ai.user_ora", raise_if_not_found=False)
        if not ora or not self.res_model or self.res_model not in self.env.registry:
            return
        record = self.env(user=ora.id, su=True)[self.res_model].browse(self.res_id).exists()
        if record and hasattr(record, "_message_post"):
            record._message_post(body_html=text_to_html(text), message_type="note")

    # ------------------------------------------------------------ hooks of a turn
    @api.private
    def _answers_elsewhere(self) -> bool:
        """Whether the answer is posted where the question was asked (:meth:`_post_to_thread`)."""
        return bool(self.res_model)

    @api.private
    def _turn_context(self) -> dict[str, Any]:
        """What a turn adds to the context its tools run with, e.g. ``access_audience``: the
        users who will read the answer."""
        return {}

    @api.private
    def _turn_tools(self, tools: list[Any]) -> list[Any]:
        """The tools of ``ai.toolbox`` this chat may use."""
        return tools

    @api.private
    def _tell_working(self) -> None:
        """Called before the model is asked, to say so where the answer will be."""

    @api.private
    def _system_prompt(self) -> str:
        """The instructions sent first (the same all day, so providers can cache them)."""
        self.ensure_one()
        user = self.user_id
        prompt = SYSTEM.format(name=self._ora_name(), version=__version__,
                               today=self._today(user.tz), user=user.name,
                               company=self.env.company.name)  # fmt: skip
        return prompt if user.has_group("base.group_admin") else prompt + NOT_ADMIN

    @api.model
    @api.private
    def _today(self, tz: str | None) -> str:
        """The date where the user is, e.g. ``Monday 2026-12-14``."""
        try:
            zone = ZoneInfo(tz or "UTC")
        except (ValueError, ZoneInfoNotFoundError):  # unknown here: no time zone data
            zone = UTC
        return datetime.now(zone).strftime("%A %Y-%m-%d")

    @api.private
    def _history(self) -> list[Message]:
        """The conversation for the model: every tool call answered (calls whose actions
        were dropped get a "not run" result)."""
        self.ensure_one()
        result: list[Message] = []
        open_calls: list[ToolCall] = []

        def close_calls(answered: list[ToolResult]) -> list[ToolResult]:
            ids = {r.call_id for r in answered}
            missing = [ToolResult(c.id, c.name, NOT_RUN, is_error=True)
                       for c in open_calls if c.id not in ids]  # fmt: skip
            order = {c.id: i for i, c in enumerate(open_calls)}
            return sorted([*answered, *missing], key=lambda r: order.get(r.call_id, 1 << 30))

        for row in self.message_ids:
            if row.role == "tool":
                stored = Message.from_json(row.parts) if row.parts else Message("user", [])
                if open_calls:
                    result.append(Message("user", list(close_calls(stored.tool_results))))
                    open_calls = []
                continue
            if open_calls:
                result.append(Message("user", list(close_calls([]))))
                open_calls = []
            if row.parts:
                message = Message.from_json(row.parts)
                if row.role == "user" and row.attachment_ids:
                    documents = self.env["ai.document"]._parts(row.attachment_ids)
                    message = Message("user", [*message.parts, *documents])
            elif row.role == "user":
                message = Message.user(row.content or "")
            else:
                message = Message.assistant(row.content or "")
            result.append(message)
            open_calls = list(message.tool_calls) if message.role == "assistant" else []
        if open_calls:
            result.append(Message("user", list(close_calls([]))))
        return result

    @api.private
    def _complete_tool_results(self, results: dict[str, ToolResult]) -> None:
        """Add the results of decided actions to the chat's last tool message."""
        self.ensure_one()
        last = self.message_ids.filtered(lambda m: m.role == "tool")[-1:]
        if not last:
            return
        stored = Message.from_json(last.parts) if last.parts else Message("user", [])
        known = {r.call_id for r in stored.tool_results}
        parts = [*stored.tool_results, *(r for k, r in results.items() if k not in known)]
        last.write({
            "parts": Message("user", list(parts)).to_json(),
            "content": "\n".join(f"{p.name}: {p.content[:200]}" for p in parts),
        })  # fmt: skip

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
    attachment_ids = fields.Many2many("sys.attachment", string="Files",
                                      help="Files sent with a question.")  # fmt: skip

    @view(id="chat_message_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("role"), ui.field("content"), ui.field("create_date"))
