# SPDX-License-Identifier: Apache-2.0
# pyright: reportAttributeAccessIssue=false
"""Messages of rooms, the reactions to them and the records they show."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import timedelta
from typing import Any

import sqlalchemy as sa

from modora import _, _for
from modora.addons.base.models.sys_privacy import EXPORT_LIMIT, scrub
from modora.addons.discuss.models.settings import KEEP
from modora.addons.discuss.text import to_html
from modora.exceptions import AccessError, UserError
from modora.orm import api, fields, models
from modora.orm.domains import And, Cond, Node
from modora.tools import sql

REPLY_EXCERPT = 140
MAX_CARDS = 50
MAX_REACTIONS = 30
"""Different emoji on one message."""
GC_BATCH = 2_000


class DiscussMessage(models.Model):
    _name = "discuss.message"
    _description = "Message of a room"
    _order = "id desc"
    _rec_name = "text"
    _follow_changes = False
    _search_fields = ("text",)

    room_id = fields.Many2one("discuss.room", string="Room", required=True, ondelete="cascade")
    author_id = fields.Many2one("auth.user", string="Author", ondelete="set null", index=True)
    date = fields.Datetime(required=True, default=fields.Datetime.now)
    text = fields.Text(help="As it was typed: what is searched and edited.")
    body = fields.Html(help="What is shown: made from the text, or sanitized.")
    source = fields.Boolean(default=True, help="The body was made from the text.")
    reply_to_id = fields.Many2one("discuss.message", string="Answers", ondelete="set null",
                                  index=True)  # fmt: skip
    mentions = fields.Json(help="Ids of the users mentioned.")
    everyone = fields.Boolean(help="@all: every member is mentioned.")
    attachment_ids = fields.Many2many("sys.attachment", string="Files")
    reaction_ids = fields.One2many("discuss.reaction", "message_id", string="Reactions")
    reference_ids = fields.One2many("discuss.reference", "message_id", string="Records")
    call_id = fields.Many2one("discuss.call", string="Call", ondelete="set null", index=True,
                              help="The message is what stays of a call.")  # fmt: skip
    edited_date = fields.Datetime("Edited")
    deleted_date = fields.Datetime("Deleted")
    pinned_date = fields.Datetime("Pinned")
    pinned_by_id = fields.Many2one("auth.user", string="Pinned by", ondelete="set null")

    _stream_idx = models.Index("room_id", "id")
    _pinned_idx = models.Index("room_id", "pinned_date", where="pinned_date IS NOT NULL")
    _date_idx = models.Index("date")

    # ------------------------------------------------------------ devices
    @api.private
    def _push(self, user_ids: list[int]) -> int:
        """Tell the devices of these people of a direct chat who did not read it yet (a job)."""
        message = self.sudo().exists()
        if not message or message.deleted_date:
            return 0
        room = message.room_id
        waiting = self.env["discuss.member"].sudo().search_read(
            [("room_id", "=", room.id), ("user_id", "in", user_ids), ("muted", "=", False),
             "|", ("last_read_id", "=", False), ("last_read_id", "<", message.id)],
            ["user_id"],
        )  # fmt: skip
        author = message.author_id.name or "Someone"
        langs = {user.id: user.lang for user in self.env["auth.user"].sudo().browse(user_ids)}
        text = (message.text or "").strip() or ", ".join(message.attachment_ids.mapped("name"))
        return self.env["mail.device"]._send(
            {
                "user_id": row["user_id"], "kind": "direct", "tag": f"discuss-{message.id}",
                "who": _for(langs[row["user_id"]], "{author} wrote to you", author=author),
                "title": author, "body": text or _for(langs[row["user_id"]], "sent something"),
                "url": f"/web/discuss/{room.id}?message={message.id}",
            }
            for row in waiting
        )  # fmt: skip

    # ------------------------------------------------------------ reading
    @api.private
    def _payload(self) -> list[dict[str, Any]]:
        """The messages as clients show them (the caller checked who asks): everything in a
        constant number of queries."""
        su = self.sudo()
        result = []
        for m in su:
            reactions: dict[str, list[dict[str, Any]]] = {}
            for reaction in m.reaction_ids:
                user = reaction.user_id
                reactions.setdefault(reaction.emoji, []).append({"id": user.id, "name": user.name})
            reply = m.reply_to_id
            result.append({
                "id": m.id,
                "room_id": m.room_id.id,
                "author": {"id": m.author_id.id, "name": m.author_id.name} if m.author_id else None,
                "date": m.date.isoformat(sep=" ", timespec="seconds"),
                "body": m.body or "",
                "text": (m.text or "") if m.source else None,
                "mentions": list(m.mentions or []),
                "everyone": bool(m.everyone),
                "reply": {
                    "id": reply.id, "author": reply.author_id.name or None,
                    "text": None if reply.deleted_date else (reply.text or "")[:REPLY_EXCERPT],
                } if reply else None,
                "files": [{"id": f.id, "name": f.name, "mimetype": f.mimetype or "",
                           "size": f.size or 0} for f in m.attachment_ids.sorted("id")],
                "records": [{"model": r.res_model, "id": r.res_id} for r in m.reference_ids],
                "reactions": [{"emoji": e, "users": users} for e, users in reactions.items()],
                "call": m.call_id._line() if m.call_id else None,
                "edited": bool(m.edited_date),
                "deleted": bool(m.deleted_date),
                "pinned": bool(m.pinned_date),
            })  # fmt: skip
        return result

    @api.private
    def _newest(self, node: Node, limit: int) -> Any:
        """The newest messages of ``node`` that were not deleted."""
        if self.env.cr.dialect == "postgresql":
            # a page is found in a few milliseconds from the end back or through the word
            # index; starting parallel workers for it takes longer than the search
            self.env.cr.execute(sql("SET LOCAL max_parallel_workers_per_gather = 0"))
        return self.search(And((node, Cond("deleted_date", "=", False))), order="id desc",
                           limit=max(1, limit))  # fmt: skip

    @api.private
    def _here(self) -> Any:
        """This message as superuser, once the current user is known to be in its room."""
        self.ensure_one()
        message = self.sudo().exists()
        if not message:
            raise AccessError(_("You are not a member of this room."))
        message.room_id.with_env(self.env)._me()
        if message.deleted_date:
            raise UserError(_("This message was deleted."))
        return message

    @api.private
    def _changed(self) -> dict[str, Any]:
        """Send the message as it is now to the room; returns it."""
        self.env.flush_all()
        payload = self._payload()[0]
        self.room_id._tell("discuss.message/changed", payload)
        return payload

    # ------------------------------------------------------------ one's own messages
    @api.tool(confirm=True, listed=True)
    def edit(self, text: str, mention_ids: Sequence[int] | None = None) -> dict[str, Any]:
        """The author changes what they wrote. People mentioned only now are told; those
        mentioned before are not told twice."""
        message = self._here()
        if message.author_id.id != self.env.uid:
            raise AccessError(_("Only the author may change a message."))
        if not message.source:
            raise UserError(_("This message was not typed, so it cannot be edited."))
        from modora.addons.discuss.models.room import MAX_TEXT

        text = (text or "").strip()
        if not (text or message.attachment_ids or message.reference_ids):
            raise UserError(_("Write something first, or delete the message."))
        if len(text) > MAX_TEXT:
            raise UserError(
                _("Messages are limited to {MAX_TEXT:,} characters.", MAX_TEXT=MAX_TEXT)
            )
        room = message.room_id
        before = set(message.mentions or [])
        mentioned, names = room._mentioned(mention_ids or ())
        linked = room.with_env(self.env)._records(text)
        known = {(r.res_model, r.res_id) for r in message.reference_ids}
        message.write({
            "text": text, "body": to_html(text, names, message.everyone), "mentions": mentioned,
            "edited_date": fields.Datetime.now(),
            "reference_ids": [("create", 0, {"res_model": model, "res_id": id_})
                              for model, id_ in linked if (model, id_) not in known],
        })  # fmt: skip
        room._notify_mentions(message, [uid for uid in mentioned if uid not in before], False)
        return message._changed()

    @api.tool(confirm=True, listed=True)
    def remove(self) -> bool:
        """The author, or an owner of the room, deletes a message: its text, files, reactions
        and records are gone, only its place stays, so that answers to it keep theirs."""
        message = self._here()
        if message.author_id.id != self.env.uid:
            message.room_id.with_env(self.env)._check_owner()
        message.attachment_ids.unlink()
        message.reaction_ids.unlink()
        message.reference_ids.unlink()
        message.write({"text": False, "body": False, "mentions": [], "everyone": False,
                       "pinned_date": False, "pinned_by_id": False,
                       "deleted_date": fields.Datetime.now()})  # fmt: skip
        message._changed()
        return True

    # ------------------------------------------------------------ everybody's
    @api.tool(confirm=True, listed=True)
    def react(self, emoji: str) -> dict[str, Any]:
        """Add an emoji to a message, or take one's own back."""
        message = self._here()
        emoji = str(emoji or "").strip()
        if not 0 < len(emoji) <= 12 or any(c.isascii() and c not in "#*0123456789" for c in emoji):
            raise UserError(_("React with an emoji."))
        given = message.reaction_ids.filtered(lambda r: r.emoji == emoji)
        mine = given.filtered(lambda r: r.user_id.id == self.env.uid)
        if mine:
            mine.unlink()
        elif not given and len(set(message.reaction_ids.mapped("emoji"))) >= MAX_REACTIONS:
            raise UserError(_("This message has enough different reactions."))
        else:
            message.reaction_ids.create(
                {"message_id": message.id, "user_id": self.env.uid, "emoji": emoji}
            )
        return message._changed()

    @api.tool(confirm=True, listed=True)
    def pin(self, pinned: bool = True) -> dict[str, Any]:
        """Keep a message at hand for everybody in the room, or not any more."""
        message = self._here()
        message.write({"pinned_date": fields.Datetime.now() if pinned else False,
                       "pinned_by_id": self.env.uid if pinned else False})  # fmt: skip
        return message._changed()

    # ------------------------------------------------------------ records
    @api.model
    @api.readonly
    def cards(self, records: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        """What the current user sees of ``records`` (``[{"model", "id"}]``) shown in messages:
        ``{"model", "id", "name", "label", "url"}``, only those they may read."""
        by_model: dict[str, set[int]] = {}
        for row in list(records)[:MAX_CARDS]:
            if isinstance(row, Mapping) and type(row.get("id")) is int:
                by_model.setdefault(str(row.get("model")), set()).add(row["id"])
        result = []
        for name, ids in by_model.items():
            if name not in self.env.registry:
                continue
            model = self.env[name]
            if model._abstract or model._transient or not model._access_info("read")[0]:
                continue
            rows = model.with_context(active_test=False).search_read(
                [("id", "in", sorted(ids))], ["display_name"]
            )
            paths = self.env["sys.action"]._record_paths(name, [row["id"] for row in rows])
            result += [
                {"model": name, "id": row["id"], "name": row["display_name"],
                 "label": model._description or name, "url": paths.get(row["id"])}
                for row in rows
            ]  # fmt: skip
        return result

    @api.model
    @api.readonly
    @api.tool(listed=True)
    def about(self, model: str, res_id: int, limit: int = 30) -> list[dict[str, Any]]:
        """What was said about a record the user may read, in the rooms they are in, newest
        first (each message with its ``room`` name)."""
        if model not in self.env.registry or self.env.registry[model]._abstract:
            raise UserError(_("Unknown model {model!r}.", model=model))
        self.env[model].browse(int(res_id)).check_access("read")
        found = self.search(
            [("reference_ids.res_model", "=", model), ("reference_ids.res_id", "=", int(res_id)),
             ("deleted_date", "=", False)],
            order="id desc", limit=max(1, min(int(limit), 100)),
        )  # fmt: skip
        names = {room.id: room.display_name for room in found.mapped("room_id")}
        return [{**row, "room": names.get(row["room_id"], "")} for row in found._payload()]

    # ------------------------------------------------------------ retention and privacy
    def unlink(self) -> bool:
        files = self.sudo().mapped("attachment_ids")
        result = super().unlink()
        files.unlink()
        return result

    @api.model
    @api.private
    def _gc(self) -> int:
        """Delete the messages older than the period set for their kind of room (Settings; none:
        kept), pinned ones excepted; returns how many. A scheduled action."""
        config = self.env["sys.config"].sudo()
        deleted = 0
        for kind, key in KEEP.items():
            value = str(config.get_param(key) or "")
            days = int(value) if value.isdigit() else 0
            if not days:
                continue
            limit = fields.Datetime.now() - timedelta(days=days)
            old = [("room_id.kind", "=", kind), ("date", "<", limit), ("pinned_date", "=", False)]
            self.env["discuss.call"]._gc(kind, limit)
            messages = self.sudo()
            while found := messages.search(old, order="id", limit=GC_BATCH):
                deleted += len(found)
                found.unlink()
                self.env.flush_all()
                self.env.invalidate_all(flush=False)
        return deleted

    @api.private
    def _erase_references(self, model_name: str, ids: list[int], texts: list[str]) -> None:
        """Erased contacts: their names, addresses and numbers leave every message. What a
        user wrote loses its author when the user is deleted."""
        if model_name == "contact.contact":
            scrub(self.env.cr, self._sa_table, ["text", "body"], texts, sa.true())

    @api.private
    def _export_references(self, model_name: str, ids: list[int]) -> list[dict[str, Any]]:
        """What the users behind these contacts wrote."""
        if model_name != "contact.contact":
            return []
        users = self.env["auth.user"].sudo().with_context(active_test=False).search(
            [("contact_id", "in", ids)]
        )  # fmt: skip
        found = self.sudo().search([("author_id", "in", users.ids), ("deleted_date", "=", False)],
                                   limit=EXPORT_LIMIT) if users else self.browse()  # fmt: skip
        if not found:
            return []
        return [{
            "model": self._name, "description": self._description, "field": "author_id",
            "records": [[m.id, f"{m.date.isoformat(sep=' ')}: {m.text or ''}"] for m in found],
        }]  # fmt: skip


class DiscussReaction(models.Model):
    _name = "discuss.reaction"
    _description = "Reaction to a message"
    _order = "id"
    _rec_name = "emoji"
    _log_access = False
    _follow_changes = False

    message_id = fields.Many2one("discuss.message", required=True, ondelete="cascade")
    user_id = fields.Many2one("auth.user", string="User", required=True, ondelete="cascade",
                              index=True)  # fmt: skip
    emoji = fields.Char(required=True)

    _once = models.UniqueIndex("message_id", "user_id", "emoji")


class DiscussReference(models.Model):
    _name = "discuss.reference"
    _description = "Record in a message"
    _order = "id"
    _rec_name = "res_model"
    _log_access = False
    _follow_changes = False

    message_id = fields.Many2one("discuss.message", required=True, ondelete="cascade", index=True)
    res_model = fields.Char(string="Model", required=True)
    res_id = fields.Integer(string="Record", required=True)

    _record_idx = models.Index("res_model", "res_id")
