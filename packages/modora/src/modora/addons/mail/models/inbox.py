# SPDX-License-Identifier: Apache-2.0
"""The inbox: what each user should look at (mentions, assignments, messages on records they
follow, activities due), with unread counters pushed over the bus.

Each user chooses how to hear about new items (``auth.user.notify_by``): in the app only, by
email (one email per item, sent by a job), or in a daily digest email (one email per day
listing the day's items, :meth:`MailInbox._cron_digest`).
"""

from __future__ import annotations

import email.utils
import html
from collections import defaultdict
from collections.abc import Iterable, Mapping
from email.message import EmailMessage
from typing import Any

import sqlalchemy as sa

from modora import _for, ui, view
from modora.addons.base.models.sys_privacy import scrub
from modora.addons.mail.transport import deliver
from modora.orm import api, fields, models
from modora.tools.html import html_to_text
from modora.tools.i18n import direction

KINDS = [
    ("mention", "Mention"),
    ("assignment", "Assignment"),
    ("message", "Message"),
    ("activity", "Activity due"),
    ("reminder", "Reminder"),
    ("call", "Missed call"),
    ("approval", "Approval"),
    ("warning", "Warning"),
]
PRIORITY = {"warning": 0, "approval": 0, "mention": 1, "assignment": 2, "activity": 3, "reminder": 4, "call": 5,
            "message": 6}  # fmt: skip
"""When one message gives a user several items, the first of these kinds is kept."""
PUSHED = {"mention": "mention", "assignment": "activity", "activity": "activity",
          "reminder": "reminder", "warning": "reminder", "approval": "approval"}  # fmt: skip
"""The kinds the user's devices are told of, as what users choose from (``mail.device``)."""
EMAIL_STATES = [("none", "Not emailed"), ("pending", "To send"), ("sent", "Sent")]
NOTIFY_CHOICES = [("inbox", "In the app"), ("email", "By email"), ("digest", "Daily digest")]


def inbox_channel(uid: int) -> str:
    return f"user:{uid}"


class MailInbox(models.Model):
    _name = "mail.inbox"
    _description = "Inbox item"
    _order = "date desc, id desc"
    _rec_name = "summary"
    _log_access = False

    user_id = fields.Many2one("auth.user", string="User", required=True, ondelete="cascade",
                              index=True)  # fmt: skip
    kind = fields.Selection(KINDS, required=True)
    date = fields.Datetime(default=fields.Datetime.now, required=True)
    summary = fields.Char(required=True)
    body = fields.Html(help="An excerpt of the message, sanitized.")
    res_model = fields.Char(string="Model")
    res_id = fields.Integer(string="Record")
    record_name = fields.Char(string="Record name")
    url = fields.Char(string="Address", help="Where the web client opens the record.")
    message_id = fields.Many2one("mail.message", string="Message", ondelete="cascade")
    activity_id = fields.Many2one("mail.activity", string="Activity", ondelete="set null")
    author_id = fields.Many2one("auth.user", string="From", ondelete="set null")
    is_read = fields.Boolean(string="Read", default=False)
    email_state = fields.Selection(EMAIL_STATES, default="none", required=True)

    _unread_idx = models.Index("user_id", "is_read")
    _email_idx = models.Index("email_state", where="email_state = 'pending'")

    # ------------------------------------------------------------ creating
    @api.private
    def _erase_references(self, model_name: str, ids: list[int], texts: list[str]) -> None:
        if model_name == "contact.contact":
            scrub(self.env.cr, self._sa_table, ["summary", "body", "record_name"], texts, sa.true())

    @api.private
    def _notify(self, items: Iterable[Mapping[str, Any]]) -> Any:
        """Create inbox items (``user_id``, ``kind``, ``summary`` and the other fields) in one
        batch: items for the author themself and duplicates (same user and message: the most
        important kind wins) are dropped; each user's unread count is pushed over the bus, and
        email notifications are queued. An item with ``push`` false is not told on devices."""
        su = self.sudo()
        chosen: dict[tuple[int, Any], dict[str, Any]] = {}
        for item in items:
            values = dict(item)
            if not values.get("user_id") or values["user_id"] == values.get("author_id"):
                continue
            key = (values["user_id"], values.get("message_id") or values.get("activity_id")
                   or object())  # fmt: skip
            current = chosen.get(key)
            if current is None or PRIORITY[values["kind"]] < PRIORITY[current["kind"]]:
                chosen[key] = values
        if not chosen:
            return su.browse()
        users = su.env["auth.user"].browse(sorted({v["user_id"] for v in chosen.values()}))
        choices = {user.id: (user.notify_by or "inbox", bool(user.email)) for user in users}
        unsaid = {key for key, values in chosen.items() if not values.pop("push", True)}
        paths: dict[tuple[Any, Any], str] = {}
        by_model: dict[str, set[int]] = defaultdict(set)
        for values in chosen.values():
            if values.get("res_model") and values.get("res_id"):
                by_model[values["res_model"]].add(values["res_id"])
        for model, ids in by_model.items():
            for res_id, path in su.env["sys.action"]._record_paths(model, sorted(ids)).items():
                paths[(model, res_id)] = path
        rows = []
        for values in chosen.values():
            notify_by, has_email = choices.get(values["user_id"], ("inbox", False))
            pending = notify_by in ("email", "digest") and has_email
            if values["kind"] == "warning":  # whatever they chose
                pending = has_email
            if notify_by == "email" and values.get("emailed"):
                pending = False  # a follower already received this message by email
            values.pop("emailed", None)
            values.setdefault("url", paths.get((values.get("res_model"), values.get("res_id"))))
            values["email_state"] = "pending" if pending else "none"
            rows.append(values)
        created = su.create(rows)
        immediate = created.filtered(
            lambda item: (
                item.email_state == "pending"
                and (item.kind == "warning" or choices[item.user_id.id][0] == "email")
            )
        )
        if immediate:
            immediate.with_delay(queue="mail", priority=30, description="Notify by email")._email()
        su._push_counts(users.ids)
        news = created.browse(
            [item.id for key, item in zip(chosen, created, strict=True)
             if key not in unsaid and item.kind in PUSHED]
        )  # fmt: skip
        su.env["mail.device"]._tell(news, news.mapped("user_id").ids)
        return created

    @api.private
    def _push(self, user_ids: list[int]) -> int:
        """Tell the devices of these users of their items they did not read yet (a job)."""
        items = self.sudo().exists().filtered(
            lambda item: not item.is_read and item.user_id.id in user_ids
        )  # fmt: skip
        return self.env["mail.device"]._send(
            {
                "user_id": item.user_id.id, "kind": PUSHED[item.kind], "tag": f"inbox-{item.id}",
                "who": item._who(), "title": item.summary, "url": item.url,
                "body": html_to_text(item.body or "") or item.record_name or "",
            }
            for item in items
        )  # fmt: skip

    @api.private
    def _who(self) -> str:
        """The item in a line that tells nothing of its content."""
        lang = self.user_id.lang
        author = self.author_id.name or _for(lang, "Someone")
        return {
            "mention": _for(lang, "{author} mentioned you", author=author),
            "assignment": _for(lang, "{author} gave you an activity", author=author),
            "reminder": _for(lang, "Something begins soon"),
            "approval": _for(lang, "{author} asks for your approval", author=author),
        }.get(self.kind) or _for(lang, "An activity is due")

    @api.private
    def _push_counts(self, user_ids: Iterable[int]) -> None:
        """Send each user's unread count on their bus channel (one query)."""
        ids = list(user_ids)
        if not ids:
            return
        groups = self.sudo().read_group(
            [("user_id", "in", ids), ("is_read", "=", False)], ["user_id"], ["__count"]
        )
        counts = {row["user_id"]: row["__count"] for row in groups}
        self.env["sys.bus"].sudo()._send_many(
            (inbox_channel(uid), "mail.inbox/changed", {"unread": counts.get(uid, 0)})
            for uid in ids
        )

    # ------------------------------------------------------------ reading (the user's own)
    @api.model
    @api.readonly
    @api.tool(listed=True)
    def load(self, limit: int = 30, unread_only: bool = False) -> dict[str, Any]:
        """The current user's latest items and unread count (``unread_due``: how many of the
        unread ones are notices of activities still to do)."""
        domain: list[Any] = [("user_id", "=", self.env.uid)]
        if unread_only:
            domain.append(("is_read", "=", False))
        su = self.sudo()
        items = su.search(domain, limit=max(1, min(int(limit), 200)))
        unread = [("user_id", "=", self.env.uid), ("is_read", "=", False)]
        buttons = items._buttons()
        return {
            "unread": su.search_count(unread),
            "unread_due": su.search_count(
                [*unread, ("kind", "=", "activity"), ("activity_id", "!=", False)]
            ),
            "items": [
                {
                    "id": item.id,
                    "kind": item.kind,
                    "date": item.date.isoformat(sep=" ") if item.date else None,
                    "summary": item.summary,
                    "body": item.body or "",
                    "record_name": item.record_name or "",
                    "res_model": item.res_model or None,
                    "res_id": item.res_id or None,
                    "url": item.url or None,
                    "author": item.author_id.name or None,
                    "is_read": item.is_read,
                    "buttons": buttons.get(item.id, []),
                }
                for item in items
            ],
        }

    @api.private
    def _buttons(self) -> dict[int, list[dict[str, Any]]]:
        """What can be done about these items without opening them, by their id: buttons with
        ``label``, ``model``, ``method`` and ``ids``; ``primary``: the first choice; ``ask``: the
        question whose answer the method takes. Modules add theirs."""
        return {}

    @api.model
    @api.readonly
    def unread_count(self) -> int:
        """How many items of the current user are unread."""
        return self.sudo().search_count([("user_id", "=", self.env.uid), ("is_read", "=", False)])

    @api.private
    def _settle(self, activity_ids: list[int]) -> None:
        """Mark the items about these activities read: they are done, or gone."""
        items = self.sudo().search([("activity_id", "in", activity_ids), ("is_read", "=", False)])
        if items:
            users = items.mapped("user_id").ids
            items.write({"is_read": True})
            self._push_counts(users)

    @api.private
    def _settle_about(self, user_id: int, res_model: str, res_id: int) -> None:
        """Mark a user's items about a record read: they are looking at it."""
        items = self.sudo().search([("user_id", "=", user_id), ("is_read", "=", False),
                                    ("res_model", "=", res_model), ("res_id", "=", res_id)])  # fmt: skip
        if items:
            items.write({"is_read": True})
            self._push_counts([user_id])

    @api.tool(confirm=True, listed=True)
    def mark_read(self) -> bool:
        """Mark the current user's items read."""
        own = self.sudo().browse(self.ids).filtered(lambda i: i.user_id.id == self.env.uid)
        own.filtered(lambda i: not i.is_read).write({"is_read": True})
        self._push_counts([self.env.uid])
        return True

    @api.model
    @api.tool(confirm=True, listed=True)
    def mark_all_read(self) -> bool:
        """Mark every item of the current user read."""
        self.sudo().search([("user_id", "=", self.env.uid), ("is_read", "=", False)]).write(
            {"is_read": True}
        )
        self._push_counts([self.env.uid])
        return True

    # ------------------------------------------------------------ email
    @api.private
    def _email(self) -> int:
        """Email each pending item to its user (a job); returns how many were sent."""
        sent = 0
        for item in self.sudo():
            if item.email_state != "pending" or not item.user_id.email:
                continue
            deliver(self.env, item._build_email(item.user_id, item.summary))
            item.email_state = "sent"
            self.env.cr.checkpoint()
            sent += 1
        return sent

    @api.private
    def _cron_digest(self) -> int:
        """Send the daily digest: one email per user who chose it and has pending items, at
        most once a day. Returns how many emails were sent."""
        su = self.sudo()
        pending = su.search([("email_state", "=", "pending")], order="user_id, date, id")
        by_user: dict[Any, list[Any]] = defaultdict(list)
        for item in pending:
            if item.user_id.notify_by == "digest":
                by_user[item.user_id].append(item)
        sent = 0
        for user, items in by_user.items():
            today = user._today()
            if user.digest_date == today or not user.email:
                continue
            records = su.browse([item.id for item in items])
            count = len(items)
            subject = (_for(user.lang, "1 new notification") if count == 1
                       else _for(user.lang, "{count} new notifications", count=count))  # fmt: skip
            deliver(self.env, records._build_email(user, subject))
            records.write({"email_state": "sent"})
            user.digest_date = today
            self.env.cr.checkpoint()
            sent += 1
        return sent

    @api.private
    def _build_email(self, user: Any, subject: str) -> EmailMessage:
        """An email to ``user`` listing the items of ``self``."""
        base = (self.env["sys.config"].sudo().get_param("web.base_url") or "").rstrip("/")
        parts_html, parts_text = [], []
        for item in self:
            link = f"{base}{item.url}" if base and item.url else ""
            title = html.escape(item.summary)
            head = f'<a href="{html.escape(link)}">{title}</a>' if link else title
            where = f" <small>({html.escape(item.record_name)})</small>" if item.record_name else ""
            parts_html.append(f"<li>{head}{where}{item.body or ''}</li>")
            text = item.summary + (f" ({item.record_name})" if item.record_name else "")
            excerpt = html_to_text(item.body or "")
            parts_text.append(f"- {text}" + (f"\n  {excerpt}" if excerpt else "")
                              + (f"\n  {link}" if link else ""))  # fmt: skip
        msg = EmailMessage()
        msg["From"] = self.env["mail.message"].sudo()._default_sender()
        msg["To"] = email.utils.formataddr((user.name or "", user.email))
        msg["Subject"] = subject
        msg["Date"] = email.utils.formatdate(localtime=False)
        domain = (msg["From"].rsplit("@", 1)[-1].strip("> ") or "localhost").lower()
        msg["Message-ID"] = email.utils.make_msgid(domain=domain)
        msg.set_content("\n".join(parts_text) or " ")
        msg.add_alternative(
            f"<!doctype html><html dir='{direction(user.lang)}'><body><ul>{''.join(parts_html)}</ul></body></html>",
            subtype="html",
        )
        return msg

    @view(id="inbox_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("date"), ui.field("user_id"), ui.field("kind"), ui.field("summary"),
            ui.field("record_name"), ui.field("is_read"), ui.field("email_state"), create=False,
        )  # fmt: skip
