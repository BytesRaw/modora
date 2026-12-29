# SPDX-License-Identifier: Apache-2.0
"""The ``mail.thread`` mixin: a discussion thread on each record of a model.

::

    class ShopOrder(models.Model):
        _name = "shop.order"
        _inherit = ["mail.thread"]

gives the model's records messages (``message_post``), followers (``message_subscribe``) and
activities (``activity_schedule``), and the ``chatter`` of form views (``ui.chatter()``).
Fields declared with ``tracking=True`` log their changes: one ``notification`` message per
record and flush, with one ``mail.message.change`` row per changed field.
Whoever can read a record can read and post on its thread: messages, followers and activities
are stored as superuser after that check. A comment emails the thread's followers through a
job; a note stays internal. Each change is announced on the bus channel
``mail.thread:<model>:<id>``, which the readers of the record may follow.
"""

from __future__ import annotations

import email.utils
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import date
from typing import Any

import sqlalchemy as sa

from modora import _, _for
from modora.addons.mail.models.activity import ACTIVITY_STATES, activity_state
from modora.addons.mail.models.message_change import change_values
from modora.exceptions import AccessError, UserError
from modora.orm import api, fields, models
from modora.orm.domains import And, Cond, Node, Not, Or, Query, RecordsOf
from modora.tools.html import html_to_text, sanitize_html, text_to_html

EXCERPT = 280
"""Characters of a message kept in inbox items."""

MESSAGE_TYPES = [
    ("comment", "Message"),
    ("note", "Note"),
    ("notification", "Notification"),
    ("email", "Email"),
]


def thread_channel(model: str, res_id: int) -> str:
    """The bus channel announcing changes to the thread of a record."""
    return f"mail.thread:{model}:{res_id}"


class MailThread(models.AbstractModel):
    _name = "mail.thread"
    _description = "Discussion thread"

    activity_state = fields.Selection(
        ACTIVITY_STATES, string="Activity state", compute="_compute_next_activity",
        search="_search_activity_state",
        help="Of the next activity: late, for today or planned.",
    )  # fmt: skip
    activity_date = fields.Date(string="Next activity", compute="_compute_next_activity",
                                search="_search_activity_date")  # fmt: skip
    activity_summary = fields.Char(string="What is next", compute="_compute_next_activity")
    activity_user_ids = fields.Many2many(
        "auth.user", string="Activities of", compute="_compute_next_activity",
        search="_search_activity_users", help="Who has something to do about the record.",
    )  # fmt: skip

    # ------------------------------------------------------------ next activity
    def _compute_next_activity(self) -> None:
        """The next activity of each record, when it is due and who has activities on it (one
        query). They are nobody's secret: whoever reads the record sees its activities."""
        first: dict[int, tuple[date, str]] = {}
        users: dict[int, list[int]] = defaultdict(list)
        for activity in self.env(su=True)["mail.activity"].search(
            [("res_model", "=", self._name), ("res_id", "in", self.ids)], order="date_deadline, id"
        ):
            first.setdefault(activity.res_id, (activity.date_deadline, activity.summary))
            users[activity.res_id].append(activity.user_id.id)
        today = fields.Date.today(self)
        for record in self:
            due, summary = first.get(record.id, (None, None))
            record.activity_date = due or False
            record.activity_summary = summary or False
            record.activity_state = activity_state(due, today) if due else False
            record.activity_user_ids = [("set", 0, list(dict.fromkeys(users[record.id])))]

    def _with_activities(self, *conditions: Cond) -> Cond:
        """The records with an activity that meets ``conditions``."""
        about = And((Cond("res_model", "=", self._name), *conditions))
        return Cond("id", "in", RecordsOf("mail.activity", about, "res_id"))

    def _search_activity_state(self, operator: str, value: Any) -> Node:
        today = fields.Date.today(self)
        late = self._with_activities(Cond("date_deadline", "<", today))
        due = self._with_activities(Cond("date_deadline", "<=", today))
        some = self._with_activities()
        found: dict[Any, Node] = {
            "overdue": late,
            "today": And((due, Not(late))),
            "planned": And((some, Not(due))),
            False: Not(some),
        }
        if operator not in ("=", "!=", "in", "not in"):
            raise ValueError(f"activity_state: operator {operator!r} is not supported")
        values = value if operator in ("in", "not in") else [value]
        node = Or(tuple(found[v or False] for v in values if (v or False) in found))
        return Not(node) if operator in ("!=", "not in") else node

    def _search_activity_date(self, operator: str, value: Any) -> Node:
        some = self._with_activities()
        if not value and operator in ("=", "!="):
            return Not(some) if operator == "=" else some
        before = self._with_activities(Cond("date_deadline", "<", value))
        until = self._with_activities(Cond("date_deadline", "<=", value))
        found: dict[str, Node] = {
            "<": before,
            "<=": until,
            ">": And((some, Not(until))),
            ">=": And((some, Not(before))),
            "=": And((until, Not(before))),
            "!=": Not(And((until, Not(before)))),
        }
        if operator not in found:
            raise ValueError(f"activity_date: operator {operator!r} is not supported")
        return found[operator]

    def _search_activity_users(self, operator: str, value: Any) -> Node:
        if value is False and operator in ("=", "!="):
            some = self._with_activities()
            return Not(some) if operator == "=" else some
        negative = operator in ("!=", "not in", "not like", "not ilike")
        plain = {"!=": "=", "not in": "in", "not like": "like", "not ilike": "ilike"}
        node = self._with_activities(Cond("user_id", plain.get(operator, operator), value))
        return Not(node) if negative else node

    @api.model
    @api.readonly
    def activity_board(
        self,
        domain: Any = None,
        limit: int = 80,
        offset: int = 0,
        user_id: int | None = None,
        spec: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """The activity view: ``{"length", "kinds", "records", "activities"}``, a page of the
        records of ``domain`` that have activities (of ``user_id`` when given), those due
        first on top, each with its name and the fields of the read specification ``spec``,
        all their activities, and the kinds in use as columns. The number of queries does not
        depend on the number of records."""
        self.check_access("read")
        su = self.env(su=True)
        activities = su["mail.activity"]
        self.env.flush_all()
        about: list[Node] = [
            Cond("res_model", "=", self._name),
            Cond("res_id", "in", RecordsOf(self._name, self._search_node(domain))),
        ]
        if user_id:
            about.append(Cond("user_id", "=", int(user_id)))
        query = Query(activities)
        res_id, due = query.table.c.res_id, sa.func.min(query.table.c.date_deadline)
        rows = self.env.cr.execute(
            query.select([res_id, sa.func.count().over().label("total")], And(tuple(about)), order=False)
            .group_by(res_id).order_by(due, res_id).limit(int(limit)).offset(int(offset))
        ).all()  # fmt: skip
        ids = [int(row[0]) for row in rows]
        found = activities.search(
            [("res_model", "=", self._name), ("res_id", "in", ids),
             *([("user_id", "=", int(user_id))] if user_id else [])],
            order="date_deadline, id",
        )  # fmt: skip
        kinds = su["mail.activity.kind"].with_context(active_test=False).search([])
        used = {a.kind_id.id for a in found}
        today = fields.Date.today(self)
        return {
            "length": int(rows[0].total) if rows else 0,
            "kinds": [{"id": k.id, "name": k.name, "icon": k.icon or None}
                      for k in kinds if k.active or k.id in used],
            "records": self.browse(ids).read_spec({"display_name": {}, **(spec or {})}),
            "activities": [
                {
                    "id": a.id,
                    "res_id": a.res_id,
                    "kind_id": a.kind_id.id or None,
                    "summary": a.summary,
                    "date_deadline": a.date_deadline.isoformat() if a.date_deadline else None,
                    "state": activity_state(a.date_deadline, today),
                    "user": a.user_id.name or "",
                    "user_id": a.user_id.id or None,
                }
                for a in found
            ],
        }  # fmt: skip

    # ------------------------------------------------------------ reading
    @api.readonly
    def message_fetch(self, limit: int = 50) -> dict[str, Any]:
        """The chatter of one record: its latest messages, followers and activities."""
        self.ensure_one()
        self.check_access("read")
        su = self.env(su=True)
        key = [("res_model", "=", self._name), ("res_id", "=", self.id)]

        def found(model: str, **options: Any) -> Any:  # with their columns, in one query
            columns = [n for n, x in su[model]._fields.items() if x.column and x.prefetch]
            return su[model].search_fetch(key, columns, **options)

        messages = found("mail.message", order="date desc, id desc", limit=int(limit))
        followers = found("mail.follower")
        activities = found("mail.activity", order="date_deadline, id")
        files = su["sys.attachment"].search_fetch(
            [*key, ("res_field", "=", False)],
            ["name", "mimetype", "size", "create_uid", "create_date"], order="id desc",
        )  # fmt: skip
        emailed = set(files._in_emails().ids)
        may = self._message_owner()
        today = fields.Date.today(self)
        tracked = {name for name, field in self._fields.items() if field.tracking}
        described = self.fields_get(sorted(tracked), ["string", "type", "selection"])
        labels = {
            name: dict(description.get("selection") or [])
            for name, description in described.items()
        }

        def changes(message: Any) -> list[dict[str, Any]]:
            result = []
            for change in message.change_ids:
                description = described.get(change.field_name)
                if description is None:  # a field the user may not read, or no longer tracked
                    continue
                old, new = change._value("old"), change._value("new")
                if description["type"] == "selection":
                    options = labels[change.field_name]
                    old, new = options.get(old, old), options.get(new, new)
                result.append({
                    "field": change.field_name, "label": description["string"],
                    "type": description["type"], "old": old, "new": new,
                })  # fmt: skip
            return result

        followed = set(followers.mapped("contact_id").ids)
        about = su["contact.contact"].browse(self._message_contacts().get(self.id, []))
        addresses = activities._addresses()
        # the reader and the authors, in one query
        users = [self.env.uid, *messages.mapped("author_id").ids, *files.mapped("create_uid").ids]
        [own_contact, *_others] = [
            user.contact_id for user in su["auth.user"].browse(list(dict.fromkeys(users)))
        ]
        return {
            "channel": thread_channel(self._name, self.id),
            "following": bool(own_contact) and own_contact in followers.mapped("contact_id"),
            "messages": [
                {
                    "id": m.id,
                    "date": m.date.isoformat(sep=" ") if m.date else None,
                    "author": m.author_id.name or m.email_from or "",
                    "author_id": m.author_id.id or None,
                    "subject": m.subject or "",
                    "body": m.body or "",
                    "message_type": m.message_type,
                    "email_state": m.email_state or None,
                    "recipients": m.recipient_ids.mapped("display_name"),
                    "attachments": [
                        {
                            "id": a.id,
                            "name": a.name,
                            "mimetype": a.mimetype or "",
                            "size": a.size or 0,
                        }
                        for a in m.attachment_ids.sorted("id")
                    ],
                    "changes": changes(m) if m.message_type == "notification" else [],
                    "deleted": bool(m.deleted_date),
                    "deletable": m.message_type in ("comment", "note")
                    and not m.deleted_date
                    and not m._emailed()
                    and may(m.author_id),
                }
                for m in messages
            ],
            # all of the record's, with a message or without one
            "files": [
                {
                    "id": f.id,
                    "name": f.name,
                    "mimetype": f.mimetype or "",
                    "size": f.size or 0,
                    "author": f.create_uid.name or "",
                    "date": f.create_date.isoformat(sep=" ") if f.create_date else None,
                    "deletable": f.id not in emailed and may(f.create_uid),
                }
                for f in files
            ],
            "can_attach": self._message_may_attach(),
            "followers": [
                {
                    "id": f.id,
                    "contact_id": f.contact_id.id,
                    "name": f.contact_id.display_name,
                    "email": f.contact_id.email or "",
                }
                for f in followers
            ],
            "suggested": [
                {"contact_id": c.id, "name": c.name, "email": c.email}
                for c in about
                if c.email and c.id not in followed
            ],
            "activities": [
                {
                    "id": a.id,
                    "summary": a.summary,
                    "kind": a.kind_id.name or None,
                    "category": a.kind_id.category or None,
                    "icon": a.kind_id.icon or None,
                    "cadence": a.cadence_id.name or None,
                    "note": a.note or "",
                    "date_deadline": a.date_deadline.isoformat() if a.date_deadline else None,
                    "url": addresses.get(a.id),
                    "user": a.user_id.name or "",
                    "user_id": a.user_id.id or None,
                    "kind_id": a.kind_id.id or None,
                    "state": activity_state(a.date_deadline, today),
                }
                for a in activities
            ],
        }

    # ------------------------------------------------------------ posting
    @api.tool(confirm=True, listed=True)
    def message_post(
        self,
        body: str = "",
        subject: str | None = None,
        message_type: str = "comment",
        recipient_ids: Sequence[int] | None = None,
        attachment_ids: Sequence[int] | None = None,
        body_html: str | None = None,
        mention_ids: Sequence[int] | None = None,
    ) -> int:
        """Post on the record: a comment is emailed to its followers, a note stays internal.
        Returns the message id.

        ``body`` is plain text (``body_html``: HTML, sanitized). A ``comment`` is emailed to
        the followers with an email address and to ``recipient_ids`` (contacts); a ``note``
        stays internal. ``attachment_ids`` are files the current user uploaded, which become
        files of the record, or files of records they may read. Users in
        ``mention_ids`` who may read the record get the message in their inbox, as do the
        users following the record.
        """
        if message_type not in ("comment", "note"):
            raise UserError(_("Post a comment or a note."))
        attachments = self.env["sys.attachment"].browse(list(attachment_ids or []))
        if attachments:
            self.check_access("read")  # before the files become the record's
            attachments._attach_to(self)
        return self._message_post(
            body_html=body_html if body_html is not None else text_to_html(body),
            subject=subject,
            message_type=message_type,
            recipient_ids=list(recipient_ids or []),
            attachment_ids=attachments.ids,
            mention_ids=list(mention_ids or []),
        ).id

    @api.private
    def _message_contacts(self) -> dict[int, list[int]]:
        """``{record id: contact ids}``: the people outside each record is about (a deal's
        customer). The composer offers to email them, and meetings about it invite them."""
        return {}

    @api.private
    def _message_post(
        self,
        *,
        body_html: str = "",
        subject: str | None = None,
        message_type: str = "notification",
        recipient_ids: Iterable[int] = (),
        email_to: str | None = None,
        email_from: str | None = None,
        attachment_ids: Iterable[int] = (),
        attachments: Iterable[tuple[str, bytes]] = (),
        notify_followers: bool | None = None,
        mention_ids: Iterable[int] = (),
    ) -> Any:
        """Post a message (server code): any message type, raw ``email_to`` addresses and new
        ``attachments`` as ``(name, content)`` pairs. Returns the ``mail.message``."""
        self.ensure_one()
        self.check_access("read")
        su = self.env(su=True)
        recipients = su["contact.contact"].browse(list(recipient_ids))
        if notify_followers is None:
            notify_followers = message_type == "comment"
        author = self.env.user
        if notify_followers:
            followers = (
                su["mail.follower"]
                .search([("res_model", "=", self._name), ("res_id", "=", self.id)])
                .mapped("contact_id")
            )
            own = (author.email or "").lower()
            recipients |= followers.filtered(lambda c: c.email and c.email.lower() != own)
        new_attachments = su["sys.attachment"]
        for name, content in attachments:
            new_attachments |= su["sys.attachment"].create(
                {"name": name, "content": content, "res_model": self._name, "res_id": self.id}
            )
        emails = recipients.filtered("email")
        outgoing = bool(emails or email_to) and message_type != "note"
        message = su["mail.message"].create(
            {
                "res_model": self._name,
                "res_id": self.id,
                "record_name": self.display_name,
                "message_type": message_type,
                "subject": subject or False,
                "body": sanitize_html(body_html),
                "author_id": author.id,
                "email_from": email_from or False,
                "email_to": email_to or False,
                "recipient_ids": [("set", 0, recipients.ids)],
                "attachment_ids": [("set", 0, [*attachment_ids, *new_attachments.ids])],
                "email_state": "outgoing" if outgoing else False,
            }
        )
        if outgoing:
            message.with_delay(queue="mail", priority=20, description="Send email")._send()
        self._notify_inbox(
            message, list(mention_ids), {c.id for c in emails} if outgoing else set()
        )
        self._notify_thread("mail.message/new", {"id": message.id})
        return message.with_env(self.env)

    @api.private
    def _notify_inbox(self, message: Any, mention_ids: list[int], emailed: set[int]) -> None:
        """Inbox items for a new message: the mentioned users who may read the record, and the
        users following it (for messages and notes). ``emailed``: contacts it is emailed to."""
        self.ensure_one()
        su = self.env(su=True)
        author = message.author_id
        author_name = (
            author.name
            or email.utils.parseaddr(message.email_from or "")[0]
            or (email.utils.parseaddr(message.email_from or "")[1] or "Someone")
        )
        excerpt = html_to_text(message.body or "").strip()
        if not excerpt:  # files without a word
            excerpt = ", ".join(message.attachment_ids.sorted("id").mapped("name"))
        if len(excerpt) > EXCERPT:
            excerpt = excerpt[: EXCERPT - 1].rstrip() + "…"
        common = {
            "res_model": self._name, "res_id": self.id, "record_name": message.record_name,
            "message_id": message.id, "author_id": author.id or False,
            "body": text_to_html(excerpt),
        }  # fmt: skip
        items: list[dict[str, Any]] = []
        for user in su["auth.user"].browse(mention_ids).exists():
            try:
                self.with_user(user).check_access("read")
            except AccessError:
                continue
            items.append({**common, "user_id": user.id, "kind": "mention",
                          "summary": _for(user.lang, "{author} mentioned you", author=author_name)})  # fmt: skip
        if message.message_type in ("comment", "note", "email"):
            contacts = (
                su["mail.follower"]
                .search([("res_model", "=", self._name), ("res_id", "=", self.id)])
                .mapped("contact_id")
            )
            if contacts:
                users = su["auth.user"].search([("contact_id", "in", contacts.ids)])
                items.extend(
                    {**common, "user_id": user.id, "kind": "message",
                     "summary": _for(user.lang, "{author} wrote on {record}", author=author_name,
                                     record=message.record_name),
                     "emailed": user.contact_id.id in emailed}
                    for user in users
                )  # fmt: skip
        if items:
            su["mail.inbox"]._notify(items)

    # ------------------------------------------------------------ files, and taking back
    @api.private
    def _message_may_attach(self) -> bool:
        """Whether the user may add files to the record: who may change it."""
        try:
            self.check_access("write")
        except AccessError:
            return False
        return True

    @api.private
    def _message_owner(self) -> Callable[[Any], bool]:
        """Whether something is the current user's to delete, by who wrote or added it: their
        own, and everything for administrators."""
        uid = self.env.uid
        admin = self.env.su or self.env.user.has_group("base.group_admin")
        return lambda user: admin or user.id == uid

    @api.tool(confirm=True, listed=True)
    def files_add(self, attachment_ids: Sequence[int]) -> bool:
        """Add files the current user uploaded to the record, without a message: nobody is
        emailed. It takes the right to change the record."""
        self.ensure_one()
        self.check_access("write")
        files = self.env["sys.attachment"].browse([int(i) for i in attachment_ids]).exists()
        if not files:
            raise UserError(_("Choose a file first."))
        files._attach_to(self)
        if any((f.res_model, f.res_id) != (self._name, self.id) for f in files.sudo()):
            raise UserError(_("Only files you uploaded can be added."))
        self._notify_thread("mail.thread/files", {})
        return True

    @api.tool(confirm=True, listed=True)
    def file_delete(self, attachment_id: int) -> bool:
        """Delete a file of the record: who added it may, and administrators. One that went by
        email stays with its message."""
        self.ensure_one()
        self.check_access("read")
        file = self.env(su=True)["sys.attachment"].search(
            [("id", "=", int(attachment_id)), ("res_model", "=", self._name),
             ("res_id", "=", self.id), ("res_field", "=", False)]
        )  # fmt: skip
        if not file:
            raise UserError(_("This file is no longer here."))
        if not self._message_owner()(file.create_uid):
            raise AccessError(_("Only who added a file, or an administrator, can delete it."))
        if file._in_emails():
            raise UserError(_("This file was sent by email and stays with its message."))
        file.unlink()
        self._notify_thread("mail.thread/files", {})
        return True

    @api.tool(confirm=True, listed=True)
    def message_delete(self, message_id: int) -> bool:
        """Take back a note, or a message that was not emailed: its author may, and
        administrators. Its text, its files and its notices in inboxes are gone; only its place
        stays. Changes of fields and emails are the history of the record and stay."""
        self.ensure_one()
        self.check_access("read")
        su = self.env(su=True)
        message = su["mail.message"].search(
            [("id", "=", int(message_id)), ("res_model", "=", self._name),
             ("res_id", "=", self.id), ("deleted_date", "=", False)]
        )  # fmt: skip
        if not message:
            raise UserError(_("This message is no longer here."))
        may = self._message_owner()
        if message.message_type not in ("comment", "note") or message._emailed():
            raise UserError(_("Emails and changes are part of the record's history and stay."))
        if not may(message.author_id):
            raise AccessError(_("Only its author, or an administrator, can delete a message."))
        files = message.attachment_ids
        # not the files another message shows too, nor those of others
        others = su["mail.message"].search(
            [("attachment_ids", "in", files.ids), ("id", "!=", message.id)]
        ) if files else su["mail.message"]  # fmt: skip
        shared = set(others.mapped("attachment_ids").ids)
        own = files.filtered(
            lambda f: f.id not in shared and may(f.create_uid)
            and (f.res_model, f.res_id) == (self._name, self.id)
        )  # fmt: skip
        message.write({
            "body": False, "subject": False, "email_to": False, "email_state": False,
            "email_error": False, "recipient_ids": [("set", 0, [])],
            "attachment_ids": [("set", 0, [])], "deleted_date": fields.Datetime.now(),
        })  # fmt: skip
        own.unlink()
        items = su["mail.inbox"].search([("message_id", "=", message.id)])
        users = items.mapped("user_id").ids
        items.unlink()
        su["mail.inbox"]._push_counts(users)
        self._notify_thread("mail.message/changed", {"id": message.id})
        return True

    # ------------------------------------------------------------ incoming email
    @api.model
    @api.private
    def _message_new(self, msg: Any, route: Any) -> Any:
        """Create the record an email to ``route`` opens: its subject as the record's name,
        the route's defaults, the route's owner as ``user_id``. Override to read more."""
        values: dict[str, Any] = {}
        name_field = self._fields.get(self._rec_name or "")
        subject = str(msg.get("Subject") or "").strip()
        if name_field is not None and name_field.type == "char" and name_field.store:
            values[name_field.name] = subject or "(no subject)"
        user_field = self._fields.get("user_id")
        if (
            route.user_id
            and user_field is not None
            and user_field.type == "many2one"
            and (user_field.comodel_name == "auth.user")
        ):
            values["user_id"] = route.user_id.id
        values.update(route._defaults())
        return self.create(values)

    @api.private
    def _message_receive(self, msg: Any) -> Any:
        """Post an incoming email on the record's thread (as an ``email`` message from its
        sender, with its attachments); returns the ``mail.message``."""
        from modora.addons.mail.models.route import message_parts

        self.ensure_one()
        su = self.env(su=True)
        record = self.with_env(su)
        body, files = message_parts(msg)
        sender = str(msg.get("From") or "")
        address = email.utils.parseaddr(sender)[1].lower()
        users = su["auth.user"].search([("email", "=ilike", address)]) if address else None
        author = users.filtered(lambda u: (u.email or "").lower() == address)[:1] if users else None
        attachments = su["sys.attachment"]
        if files:
            attachments = su["sys.attachment"].create([
                {"name": name, "content": content, "mimetype": mimetype,
                 "res_model": self._name, "res_id": self.id}
                for name, content, mimetype in files
            ])  # fmt: skip
        message = su["mail.message"].create({
            "res_model": self._name, "res_id": self.id, "record_name": record.display_name,
            "message_type": "email", "subject": str(msg.get("Subject") or "") or False,
            "body": sanitize_html(body), "author_id": author.id if author else False,
            "email_from": sender or False, "message_id": str(msg.get("Message-ID") or "") or False,
            "attachment_ids": [("set", 0, attachments.ids)],
        })  # fmt: skip
        record._notify_inbox(message, [], set())
        record._notify_thread("mail.message/new", {"id": message.id})
        return message

    @api.tool(confirm=True, listed=True)
    def message_post_with_template(self, template: int | str) -> list[int]:
        """Render template ``template`` (an id or external id) for each record and post the
        result as an email; returns the message ids."""
        self.check_access("read")
        su = self.env(su=True)
        if isinstance(template, str):
            record = su.ref(template)
        else:
            record = su["mail.template"].browse(template).exists()
        if not record or record._name != "mail.template":
            raise UserError(_("Email template {template} not found.", template=template))
        record.with_env(self.env).check_access("read")
        return [record.with_env(self.env)._post(rec).id for rec in self]

    @api.private
    def _notify_thread(self, type: str, payload: dict[str, Any]) -> None:
        bus = self.env["sys.bus"].sudo()
        for record in self:
            bus._send(thread_channel(record._name, record.id), type, payload)

    # ------------------------------------------------------------ tracking
    @api.private
    def _track_changes(self, changes: dict[int, tuple[int, dict[str, Any]]]) -> None:
        """Log the changes of tracked fields since the last flush: one message per record that
        changed, with one change row per field, in one ``create`` of each model."""
        su = self.env(su=True)
        records = su[self._name].browse(list(changes)).exists()
        cache = self.env.transaction.cache
        entries: list[tuple[Any, int, list[tuple[Any, Any, Any]]]] = []
        targets: dict[str, set[int]] = defaultdict(set)
        for record in records:
            uid, before = changes[record.id]
            diffs = []
            for name, old in before.items():
                field = self._fields[name]
                field.__get__(record)
                new = cache[field].get(record.id)
                if old == new or (not old and not new and field.type != "boolean"):
                    continue
                diffs.append((field, old, new))
                if field.type == "many2one":
                    targets[field.comodel_name].update(v for v in (old, new) if v)
            if diffs:
                entries.append((record, uid, diffs))
        if not entries:
            return
        names: dict[str, dict[int, str]] = {
            model: {r.id: r.display_name for r in su[model].browse(sorted(ids)).exists()}
            for model, ids in targets.items()
        }
        messages = su["mail.message"].create([
            {"res_model": self._name, "res_id": record.id, "record_name": record.display_name,
             "message_type": "notification", "author_id": uid}
            for record, uid, _diffs in entries
        ])  # fmt: skip
        su["mail.message.change"].create([
            {"message_id": message_id, "res_model": self._name, "res_id": record.id,
             "field_name": field.name, "field_type": field.type,
             **change_values(field, old, new, names.get(field.comodel_name or "", {}))}
            for message_id, (record, _uid, diffs) in zip(messages.ids, entries, strict=True)
            for field, old, new in diffs
        ])  # fmt: skip
        changed = su[self._name].browse([record.id for record, _uid, _diffs in entries])
        changed._notify_thread("mail.message/new", {})
        people = {
            new
            for _record, _uid, diffs in entries
            for field, _old, new in diffs
            if field.type == "many2one" and field.comodel_name == "auth.user" and new
        }
        langs = {user.id: user.lang for user in su["auth.user"].browse(sorted(people))}
        assigned = [
            {"user_id": new, "kind": "assignment", "author_id": uid, "res_model": self._name,
             "res_id": record.id, "record_name": record.display_name, "message_id": message_id,
             "summary": _for(langs[new], "{record} was assigned to you",
                             record=record.display_name)}
            for message_id, (record, uid, diffs) in zip(messages.ids, entries, strict=True)
            for field, _old, new in diffs
            if field.type == "many2one" and field.comodel_name == "auth.user" and new
        ]  # fmt: skip
        if assigned:
            su["mail.inbox"]._notify(assigned)

    # ------------------------------------------------------------ followers
    @api.tool(confirm=True, listed=True)
    def message_subscribe(self, contact_ids: Sequence[int]) -> bool:
        """Make contacts follow the records (they receive the comments by email)."""
        self.check_access("read")
        self._subscribe({record.id: list(contact_ids) for record in self})
        return True

    @api.private
    def _subscribe(self, followers: dict[int, Sequence[int]]) -> None:
        """Add followers per record, ``{record id: contact ids}``, in two queries."""
        model = self.env["mail.follower"].sudo()
        contacts = {cid for ids in followers.values() for cid in ids}
        if not followers or not contacts:
            return
        existing = model.search(
            [("res_model", "=", self._name), ("res_id", "in", list(followers)),
             ("contact_id", "in", sorted(contacts))]
        )  # fmt: skip
        have = {(f.res_id, f.contact_id.id) for f in existing}
        new = [
            {"res_model": self._name, "res_id": record_id, "contact_id": cid}
            for record_id, ids in followers.items()
            for cid in dict.fromkeys(ids)
            if (record_id, cid) not in have
        ]
        if new:
            model.create(new)
            self.browse(list(followers))._notify_thread("mail.follower/changed", {})

    @api.tool(confirm=True, listed=True)
    def message_follow(self) -> bool:
        """The current user follows the records (through their own contact)."""
        self.check_access("read")
        contact = self.env.user._contacts()
        self._subscribe({record.id: contact.ids for record in self})
        return True

    @api.tool(confirm=True, listed=True)
    def message_unfollow(self) -> bool:
        """The current user stops following the records."""
        contact = self.env.user.sudo().contact_id
        return self.message_unsubscribe(contact.ids) if contact else True

    @api.tool(confirm=True, listed=True)
    def message_unsubscribe(self, contact_ids: Sequence[int]) -> bool:
        """Stop contacts from following the records."""
        self.check_access("read")
        followers = self.env["mail.follower"].sudo().search(
            [("res_model", "=", self._name), ("res_id", "in", self.ids),
             ("contact_id", "in", list(contact_ids))]
        )  # fmt: skip
        if followers:
            followers.unlink()
            self._notify_thread("mail.follower/changed", {})
        return True

    # ------------------------------------------------------------ activities
    @api.tool(confirm=True, listed=True)
    def activity_schedule(
        self,
        summary: str | None = None,
        date_deadline: str | date | None = None,
        user_id: int | None = None,
        note: str | None = None,
        kind: int | str | None = None,
    ) -> list[int]:
        """Plan an activity on each record (for ``user_id``, default the current user).

        ``kind`` (an id or external id of ``mail.activity.kind``) gives the summary and the due
        date when they are not given.
        """
        self.check_access("read")
        kind_record = self._activity_kind(kind)
        if not summary:
            summary = (kind_record.summary or kind_record.name) if kind_record else None
        if not summary:
            raise UserError(_("An activity needs a summary or a kind."))
        if not date_deadline:
            date_deadline = kind_record._deadline() if kind_record else fields.Date.today(self)
        values = [
            {
                "res_model": self._name,
                "res_id": record.id,
                "summary": summary,
                "note": note or False,
                "date_deadline": date_deadline,
                "user_id": user_id or self.env.uid,
                "kind_id": kind_record.id if kind_record else False,
            }
            for record in self
        ]
        activities = self.env["mail.activity"].sudo().create(values)
        self._notify_thread("mail.activity/changed", {})
        return activities.ids

    @api.private
    def _activity_kind(self, kind: Any) -> Any:
        if not kind:
            return None
        if isinstance(kind, str):
            found = self.env(su=True).ref(kind, raise_if_not_found=False)
        else:
            found = self.env(su=True)["mail.activity.kind"].browse(int(kind)).exists()
        if not found or found._name != "mail.activity.kind":
            raise UserError(_("Activity kind {kind} not found.", kind=kind))
        return found

    # ------------------------------------------------------------ cadences
    @api.tool(confirm=True, listed=True)
    def cadence_start(self, cadence: int | str) -> int:
        """Start a cadence (an id or external id) on the records that match its domain and are
        not in it already: its first step's activity is planned on each, in one batch. Returns
        how many records started."""
        from modora.addons.mail.models.cadence import resolve_cadence

        self.check_access("read")
        found = resolve_cadence(self.env(su=True), cadence)
        if found.model != self._name:
            raise UserError(
                _("Cadence {found} runs on {model} records.", found=found.name, model=found.model)
            )
        steps = found._steps()
        if not steps:
            raise UserError(_("Cadence {found} has no steps.", found=found.name))
        records = found._matching(self)
        running = set(found._open_activities(records.ids).mapped("res_id"))
        records = records.browse([i for i in records.ids if i not in running])
        steps[0]._plan(records, dict.fromkeys(records.ids, self.env.uid))
        if records:
            records._cadence_log(found, "started")
        return len(records)

    @api.tool(confirm=True, listed=True)
    def cadence_stop(self, cadence: int | str | None = None, reason: str = "stopped") -> int:
        """Stop a cadence (all of them by default) on the records: their open cadence
        activities are deleted. Returns how many records stopped."""
        from modora.addons.mail.models.cadence import resolve_cadence

        self.check_access("read")
        su = self.env(su=True)
        domain: list[Any] = [("res_model", "=", self._name), ("res_id", "in", self.ids),
                             ("cadence_id", "!=", False)]  # fmt: skip
        if cadence is not None:
            domain.append(("cadence_id", "=", resolve_cadence(su, cadence).id))
        activities = su["mail.activity"].search(domain)
        if not activities:
            return 0
        by_cadence: dict[Any, set[int]] = defaultdict(set)
        for activity in activities:
            by_cadence[activity.cadence_id].add(activity.res_id)
        activities.unlink()
        stopped: set[int] = set()
        for running, ids in by_cadence.items():
            self.browse(sorted(ids))._cadence_log(running, reason)
            stopped |= ids
        return len(stopped)

    @api.private
    def _cadence_log(self, cadence: Any, event: str) -> None:
        """Log a cadence event (started, finished, left, stopped) on the records, in one batch."""
        texts = {
            "started": _("Cadence started: {name}", name=cadence.name),
            "finished": _("Cadence finished: {name}", name=cadence.name),
            "left": _(
                "Cadence stopped: {name} (the record no longer matches it)", name=cadence.name
            ),
            "stopped": _("Cadence stopped: {name}", name=cadence.name),
        }
        body = text_to_html(texts[event])
        self._message_log_many(dict.fromkeys(self.ids, body))
        self._notify_thread("mail.activity/changed", {})

    @api.private
    def _message_log_many(self, bodies: dict[int, str]) -> Any:
        """Log a ``notification`` per record (``{record id: HTML body}``) with one ``create``,
        without emails; returns the messages."""
        su = self.env(su=True)
        records = su[self._name].browse(list(bodies))
        messages = su["mail.message"].create([
            {"res_model": self._name, "res_id": record.id, "record_name": record.display_name,
             "message_type": "notification", "body": sanitize_html(bodies[record.id]),
             "author_id": self.env.uid}
            for record in records
        ])  # fmt: skip
        records._notify_thread("mail.message/new", {})
        return messages

    # ------------------------------------------------------------ deletion
    def unlink(self) -> bool:
        ids = list(self.ids)
        name = self._name
        result = super().unlink()
        su = self.env(su=True)
        key = [("res_model", "=", name), ("res_id", "in", ids)]
        for model in ("mail.message", "mail.follower", "mail.activity"):
            su[model].search(key).unlink()
        su["sys.attachment"].search([*key, ("res_field", "=", False)]).unlink()
        return result
