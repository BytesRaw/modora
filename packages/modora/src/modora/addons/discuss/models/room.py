# SPDX-License-Identifier: Apache-2.0
# pyright: reportAttributeAccessIssue=false
"""Rooms: who talks where, reading and posting (ARCHITECTURE §9.9).

A room is ``open`` (its company or groups may join it), ``private`` (by invitation) or
``direct`` (one for each set of people). Only members read one, administrators included: the
record rules say so, and every method here that goes on as the superuser asks
:meth:`DiscussRoom._me` first. Code posts with :meth:`DiscussRoom._post`::

    env.ref("discuss.room_general")._post("The new price list is out")
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit

import sqlalchemy as sa

from modora import _, _for
from modora.addons.discuss.models.bus import room_channel
from modora.addons.discuss.models.member import NOTIFY
from modora.addons.discuss.text import RECORD, links, to_html
from modora.exceptions import AccessError, MissingError, UserError, ValidationError
from modora.orm import api, fields, models
from modora.orm.domains import And, Cond, Matches
from modora.tools.html import html_to_text, sanitize_html, text_to_html

KINDS = [("open", "Open"), ("private", "Private"), ("direct", "Direct")]
MAX_TEXT = 10_000
MAX_FILES = 20
MAX_PEOPLE = 20
"""People in a direct chat; more of them talk in a room."""
PAGE = 50
UNREAD_CAP = 100
"""Unread messages counted per room: clients show 99+ from here on."""
EXCERPT = 280


class DiscussRoom(models.Model):
    _name = "discuss.room"
    _description = "Room"
    _order = "name, id"
    _follow_changes = False

    name = fields.Char(help="Empty for direct chats: each member sees the others' names.")
    kind = fields.Selection(KINDS, required=True, default="private")
    description = fields.Char()
    company_id = fields.Many2one("org.company", string="Company", ondelete="cascade",
                                 help="Open rooms: whose users may join (empty: all).")  # fmt: skip
    group_ids = fields.Many2many("auth.group", string="Groups",
                                 help="Open rooms: only their members may join.")  # fmt: skip
    member_ids = fields.One2many("discuss.member", "room_id", string="Members")
    direct_key = fields.Char(copy=False, readonly=True,
                             help="The ids of the people of a direct chat.")  # fmt: skip
    active = fields.Boolean(default=True)

    _direct_once = models.UniqueIndex("direct_key", message="This direct chat exists already.")

    @api.constrains("kind", "name")
    def _check_name(self) -> None:
        for room in self:
            if room.kind != "direct" and not (room.name or "").strip():
                raise ValidationError(_("A room needs a name."))

    @api.depends("name", "kind", "member_ids.user_id")
    def _compute_display_name(self) -> None:
        for room in self:
            if room.kind != "direct":
                room.display_name = room.name or ""
                continue
            people = room.sudo().member_ids.mapped("user_id")
            others = people.filtered(lambda user: user.id != self.env.uid) or people
            room.display_name = ", ".join(others.mapped("name")) or _("Direct chat")

    # ------------------------------------------------------------ rights
    @api.private
    def _me(self) -> Any:
        """The current user's membership of this room (as superuser); an :class:`AccessError`
        when there is none, the same for a room that does not exist."""
        self.ensure_one()
        member = self.env["discuss.member"].sudo().search(
            [("room_id", "=", self.id), ("user_id", "=", self.env.uid)], limit=1
        )  # fmt: skip
        if not member:
            raise AccessError(_("You are not a member of this room."))
        return member

    @api.private
    def _check_owner(self) -> None:
        """Owners run a room; one that lost its last owner is run by its members."""
        me = self._me()
        if self.sudo().kind == "direct":
            raise UserError(_("A direct chat has nothing to set."))
        if me.role != "owner" and self.sudo().member_ids.filtered(lambda m: m.role == "owner"):
            raise AccessError(_("Only an owner of the room may do this."))

    @api.private
    def _people(self, user_ids: Iterable[Any]) -> Any:
        """The active internal users among ``user_ids`` (as superuser)."""
        ids = sorted({uid for uid in user_ids if type(uid) is int})
        users = self.env["auth.user"].sudo().search([("id", "in", ids), ("active", "=", True)])
        internal = self.env.ref("base.group_user").id
        groups = self.env["sys.access"].sudo()._groups_of_users(users.ids)
        return users.filtered(lambda user: internal in groups[user.id])

    @api.private
    def _tell(self, type_: str, payload: Any) -> None:
        """A bus message to the members who have the client open."""
        self.ensure_one()
        self.env["sys.bus"].sudo()._send(room_channel(self.id), type_, payload)

    @api.private
    def _tell_users(self, user_ids: Iterable[int], type_: str, payload: Any = None) -> None:
        """A bus message about this room to some users, on their own channel."""
        body = {"room_id": self.id, **(payload or {})}
        self.env["sys.bus"].sudo()._send_many((f"user:{uid}", type_, body) for uid in user_ids)

    # ------------------------------------------------------------ the user's rooms
    @api.model
    @api.readonly
    @api.tool(listed=True)
    def overview(self) -> list[dict[str, Any]]:
        """The current user's rooms, the one talked in last first, each with its unread
        messages (:data:`UNREAD_CAP` at most), unread mentions, last message, the user's
        choices and, for direct chats, the people. The same few queries for any number."""
        return self._overview()

    def room_info(self) -> dict[str, Any]:
        """One room as :meth:`overview` gives it."""
        self._me()
        return self._overview(self.id)[0]

    @api.private
    def _overview(self, room_id: int | None = None) -> list[dict[str, Any]]:
        self.env.flush_all()
        env = self.env(su=True)
        uid = self.env.uid
        room, member = self._sa_table, env["discuss.member"]._sa_table
        message = env["discuss.message"]._sa_table
        of_room = sa.and_(message.c.room_id == member.c.room_id, message.c.deleted_date.is_(None))
        # each count stops at the cap, so a room nobody read for a year costs no more
        some = (
            sa.select(sa.literal(1).label("one")).select_from(message)
            .where(of_room, message.c.id > member.c.last_read_id).limit(UNREAD_CAP)
            .correlate(member).subquery()
        )  # fmt: skip
        unread = sa.select(sa.func.count()).select_from(some).scalar_subquery()
        last = (
            sa.select(sa.func.max(message.c.id)).where(of_room).correlate(member).scalar_subquery()
        )
        stmt = (
            sa.select(
                room.c.id, room.c.name, room.c.kind, room.c.description,
                room.c.create_uid, member.c.role, member.c.last_read_id, member.c.notify,
                member.c.muted, member.c.pinned, unread.label("unread"), last.label("last_id"),
            )
            .join(room, room.c.id == member.c.room_id)
            .where(member.c.user_id == uid, room.c.active.is_(True))
            .order_by(sa.desc("last_id").nulls_last(), room.c.id.desc())
        )  # fmt: skip
        if room_id is not None:
            stmt = stmt.where(room.c.id == room_id)
        rows = env.cr.execute(stmt).all()
        direct = [row.id for row in rows if row.kind == "direct"]
        people: dict[int, list[dict[str, Any]]] = {}
        if direct:
            for found in env["discuss.member"].search([("room_id", "in", direct)]):
                people.setdefault(found.room_id.id, []).append(
                    {"id": found.user_id.id, "name": found.user_id.name}
                )
        mentions = {
            group["res_id"]: group["__count"]
            for group in env["mail.inbox"].read_group(
                [("user_id", "=", uid), ("is_read", "=", False), ("res_model", "=", self._name)],
                ["res_id"], ["__count"],
            )
        }  # fmt: skip
        latest = {
            m.id: {"id": m.id, "date": _iso(m.date), "author_id": m.author_id.id or None,
                   "author": m.author_id.name or None, "text": (m.text or "")[:EXCERPT]}
            for m in env["discuss.message"].browse([row.last_id for row in rows if row.last_id])
        }  # fmt: skip
        calls = env["discuss.call"]._live([row.id for row in rows]) if rows else {}
        result = []
        for row in rows:
            others = [p for p in people.get(row.id, []) if p["id"] != uid] or people.get(row.id, [])
            result.append({
                "id": row.id, "kind": row.kind, "description": row.description or "",
                "name": row.name or ", ".join(p["name"] or "" for p in others),
                "role": row.role, "notify": row.notify,
                "muted": bool(row.muted), "pinned": bool(row.pinned),
                "last_read_id": row.last_read_id or 0, "unread": row.unread,
                "mentions": mentions.get(row.id, 0), "last": latest.get(row.last_id),
                "people": people.get(row.id, []),
                "mine": row.create_uid == uid, "call": calls.get(row.id),
            })  # fmt: skip
        return result

    @api.model
    @api.readonly
    @api.tool(listed=True)
    def browse_rooms(self, search: str = "", limit: int = 50) -> list[dict[str, Any]]:
        """The open rooms the user may join and is not in, by name."""
        joined = self.env["discuss.member"].sudo().search_read(
            [("user_id", "=", self.env.uid)], ["room_id"]
        )  # fmt: skip
        domain: list[Any] = [
            ("kind", "=", "open"),
            ("id", "not in", [row["room_id"] for row in joined]),
        ]
        if search:
            domain += ["|", ("name", "ilike", search), ("description", "ilike", search)]
        rooms = self.search(domain, limit=max(1, min(int(limit), 200)))
        counts = {
            row["room_id"]: row["__count"]
            for row in self.env["discuss.member"].sudo().read_group(
                [("room_id", "in", rooms.ids)], ["room_id"], ["__count"]
            )
        }  # fmt: skip
        return [
            {"id": room.id, "name": room.name, "description": room.description or "",
             "members": counts.get(room.id, 0)}
            for room in rooms
        ]  # fmt: skip

    @api.model
    @api.readonly
    @api.tool(listed=True)
    def find_people(self, search: str = "", limit: int = 8) -> list[dict[str, Any]]:
        """The users one can talk with, by name (as far as the user may see them)."""
        limit = max(1, min(int(limit), 50))
        users = self.env["auth.user"].search(
            [("name", "ilike", search or ""), ("active", "=", True)], order="name, id",
            limit=3 * limit,
        )  # fmt: skip
        allowed = set(self._people(users.ids).ids)
        return [{"id": u.id, "name": u.name} for u in users if u.id in allowed][:limit]

    @api.model
    @api.tool(confirm=True, listed=True)
    def open_direct(self, user_ids: Sequence[int]) -> int:
        """The direct chat of the current user with these people, made when there is none (the
        same one whoever opens it). Alone: notes to oneself."""
        people = self._people([*user_ids, self.env.uid])
        if self.env.uid not in people.ids or len(people) < len({*user_ids, self.env.uid}):
            raise UserError(_("Direct chats are for the active users of this database."))
        if len(people) > MAX_PEOPLE:
            raise UserError(
                _(
                    "A direct chat has at most {MAX_PEOPLE} people: make a room.",
                    MAX_PEOPLE=MAX_PEOPLE,
                )
            )
        key = ",".join(str(uid) for uid in sorted(people.ids))
        rooms = self.sudo().with_context(active_test=False)
        found = rooms.search([("direct_key", "=", key)], limit=1)
        if found:
            return found.id
        try:
            with self.env.cr.savepoint():
                room = rooms.create({
                    "kind": "direct", "direct_key": key,
                    "member_ids": [("create", 0, {"user_id": uid}) for uid in people.ids],
                })  # fmt: skip
                self.env.flush_all()
        except ValidationError:  # somebody else opened it in this moment
            found = rooms.search([("direct_key", "=", key)], limit=1)
            if not found:
                raise
            return found.id
        room._tell_users(people.ids, "discuss.room/joined")
        return room.id

    @api.model
    @api.tool(confirm=True, listed=True)
    def create_room(
        self,
        name: str,
        kind: str = "private",
        description: str = "",
        user_ids: Sequence[int] = (),
        company_id: int | None = None,
        group_ids: Sequence[int] = (),
    ) -> int:
        """A new room owned by the current user, with ``user_ids`` invited; returns its id."""
        if kind not in ("open", "private"):
            raise UserError(_("A room is open or private."))
        [me] = self._people([self.env.uid]) or [None]
        if me is None:
            raise AccessError(_("Rooms are made by the users of this database."))
        room = self.sudo().create({
            "kind": kind, "member_ids": [("create", 0, {"user_id": me.id, "role": "owner"})],
            **self._settings({"name": name, "description": description, "company_id": company_id,
                              "group_ids": list(group_ids)}),
        })  # fmt: skip
        room = room.with_env(self.env)
        room._tell_users([me.id], "discuss.room/joined")
        if user_ids:
            room.add_members(user_ids)
        return room.id

    @api.private
    def _settings(self, values: Mapping[str, Any]) -> dict[str, Any]:
        """The values an owner may set, checked."""
        unknown = set(values) - {"name", "description", "kind", "company_id", "group_ids"}
        if unknown:
            raise UserError(
                _("A room has no setting {unknown}.", unknown=", ".join(sorted(unknown)))
            )
        result = dict(values)
        for name in ("name", "description"):
            if name in result:
                result[name] = str(result[name] or "").strip()[:200] or False
        if result.get("kind", "open") not in ("open", "private"):
            raise UserError(_("A room is open or private."))
        if result.get("company_id"):
            company = self.env["org.company"].browse(int(result["company_id"]))
            if company.id not in self.env.user.sudo().company_ids.ids:
                raise AccessError(_("You do not work in this company."))
        if "group_ids" in result:
            groups = self.env["auth.group"].browse([int(g) for g in result["group_ids"] or []])
            groups.check_access("read")
            result["group_ids"] = [("set", 0, groups.exists().ids)]
        return result

    @api.tool(confirm=True, listed=True)
    def change_room(self, values: Mapping[str, Any]) -> bool:
        """An owner changes the name, description, kind, company or groups."""
        self._check_owner()
        self.sudo().write(self._settings(values))
        room = self.sudo()
        self._tell("discuss.room/changed", {"id": self.id, "name": room.name, "kind": room.kind,
                                            "description": room.description or ""})  # fmt: skip
        return True

    @api.readonly
    @api.tool(listed=True)
    def room_settings(self) -> dict[str, Any]:
        """What an owner may set, as it is."""
        self._me()
        room = self.sudo()
        return {
            "name": room.name or "", "description": room.description or "", "kind": room.kind,
            "company_id": room.company_id.id or None,
            "group_ids": [[g.id, g.full_name] for g in room.group_ids],
        }  # fmt: skip

    @api.tool(confirm=True, listed=True)
    def archive_room(self) -> bool:
        """An owner closes the room: it leaves everybody's list, its messages stay."""
        self._check_owner()
        self.sudo().write({"active": False})
        self.env["discuss.call"]._gone(self)
        self._tell("discuss.room/closed", {"id": self.id})
        return True

    # ------------------------------------------------------------ members
    @api.private
    def _add(self, user_ids: Iterable[int]) -> list[int]:
        """Make users members (those who are not); they begin with nothing unread."""
        room = self.sudo()
        present = set(room.env["discuss.member"].search([("room_id", "=", room.id)])
                      .mapped("user_id").ids)  # fmt: skip
        new = [uid for uid in dict.fromkeys(user_ids) if uid not in present]
        if new:
            last = room.env["discuss.message"].search(
                [("room_id", "=", room.id)], order="id desc", limit=1
            )
            room.env["discuss.member"].create(
                [{"room_id": room.id, "user_id": uid, "last_read_id": last.id or 0} for uid in new]
            )
            self._tell_users(new, "discuss.room/joined")
            self._tell("discuss.room/members", {"id": self.id})
        return new

    @api.tool(confirm=True, listed=True)
    def join(self) -> bool:
        """Join an open room (the record rules say which ones)."""
        self.ensure_one()
        self.check_access("read")
        room = self.sudo().exists()
        if not room or not room.active or room.kind != "open" or not self._people([self.env.uid]):
            raise AccessError(_("This room is by invitation."))
        self._add([self.env.uid])
        return True

    @api.tool(confirm=True, listed=True)
    def leave(self) -> bool:
        """Leave a room (a direct chat stays with its people)."""
        me = self._me()
        if self.sudo().kind == "direct":
            raise UserError(_("A direct chat cannot be left; mute it instead."))
        self._drop(me)
        return True

    @api.tool(confirm=True, listed=True)
    def add_members(self, user_ids: Sequence[int]) -> list[int]:
        """Any member invites others; returns those who were not in the room yet."""
        self._me()
        if self.sudo().kind == "direct":
            raise UserError(_("Open a direct chat with everybody instead, or make a room."))
        return self._add(self._people(user_ids).ids)

    @api.tool(confirm=True, listed=True)
    def remove_member(self, user_id: int) -> bool:
        """An owner takes someone out of the room."""
        self._check_owner()
        member = self.sudo().member_ids.filtered(lambda m: m.user_id.id == user_id)
        if member:
            self._drop(member)
        return True

    @api.private
    def _drop(self, member: Any) -> None:
        user = member.user_id
        member.unlink()
        self.env["discuss.call"]._gone(self, [user.id])
        # their open pages stop receiving the room at once, whatever the page does
        self.env["sys.bus"].sudo()._revoke([user.id], room_channel(self.id))
        self.env["mail.inbox"].sudo()._settle_about(user.id, self._name, self.id)
        self._tell_users([user.id], "discuss.room/left")
        self._tell("discuss.room/members", {"id": self.id})

    @api.tool(confirm=True, listed=True)
    def set_role(self, user_id: int, role: str) -> bool:
        """An owner makes a member an owner, or an ordinary member again."""
        self._check_owner()
        if role not in ("owner", "member"):
            raise UserError(_("A member is an owner or a member."))
        self.sudo().member_ids.filtered(lambda m: m.user_id.id == user_id).write({"role": role})
        self._tell("discuss.room/members", {"id": self.id})
        return True

    @api.readonly
    @api.tool(listed=True)
    def members(self, search: str = "", limit: int = PAGE, offset: int = 0) -> dict[str, Any]:
        """The members by name, owners first: ``{"length", "members": [{"id", "name", "role"}]}``
        (``id`` is the user's)."""
        self._me()
        domain: list[Any] = [("room_id", "=", self.id), ("user_id.active", "=", True)]
        if search:
            domain.append(("user_id.name", "ilike", search))
        model = self.env["discuss.member"].sudo()
        found = model.search(domain, limit=max(1, min(int(limit), 200)), offset=int(offset),
                             order="role desc, user_id.name, id")  # fmt: skip
        return {
            "length": model.search_count(domain),
            "members": [
                {"id": m.user_id.id, "name": m.user_id.name, "role": m.role} for m in found
            ],
        }

    @api.readonly
    def can_mention(self, search: str = "", limit: int = 6) -> list[dict[str, Any]]:
        """Whom ``@`` proposes in this room: ``[{"id", "name"}]`` (an override may add who
        answers without being a member)."""
        found = self.members(search, limit)["members"]
        return [{"id": m["id"], "name": m["name"]} for m in found]

    @api.tool(confirm=True, listed=True)
    def set_choices(
        self, notify: str | None = None, muted: bool | None = None, pinned: bool | None = None
    ) -> bool:
        """What the current user wants of the room (told to their other pages)."""
        me = self._me()
        values: dict[str, Any] = {}
        if notify is not None:
            if notify not in dict(NOTIFY):
                raise UserError(_("Choose all messages, mentions or nothing."))
            values["notify"] = notify
        if muted is not None:
            values["muted"] = bool(muted)
        if pinned is not None:
            values["pinned"] = bool(pinned)
        if values:
            me.write(values)
            self._tell_users([self.env.uid], "discuss.room/choices", values)
        return True

    # ------------------------------------------------------------ reading
    @api.readonly
    def history(
        self,
        before: int | None = None,
        after: int | None = None,
        around: int | None = None,
        limit: int = PAGE,
    ) -> dict[str, Any]:
        """A page of messages, oldest first: the latest ones, those before or after a message,
        or those around it; ``older`` and ``newer`` tell whether there are more."""
        self._me()
        limit = max(1, min(int(limit), 200))
        messages = self.env["discuss.message"].sudo()
        here = [("room_id", "=", self.id)]
        older = newer = False
        if around is not None:
            half = limit // 2
            first = messages.search(
                [*here, ("id", "<", int(around))], order="id desc", limit=half + 1
            )
            second = messages.search([*here, ("id", ">=", int(around))], order="id", limit=half + 1)
            older, newer = len(first) > half, len(second) > half
            found = first[:half] | second[:half]
        elif after is not None:
            found = messages.search([*here, ("id", ">", int(after))], order="id", limit=limit + 1)
            older, newer = True, len(found) > limit
            found = found[:limit]
        else:
            domain = [*here, ("id", "<", int(before))] if before is not None else here
            found = messages.search(domain, order="id desc", limit=limit + 1)
            older, newer = len(found) > limit, before is not None
            found = found[:limit]
        return {"messages": sorted(found._payload(), key=lambda m: m["id"]),
                "older": older, "newer": newer}  # fmt: skip

    @api.readonly
    @api.tool(listed=True)
    def pinned_messages(self) -> list[dict[str, Any]]:
        """The pinned messages, the one pinned last first."""
        self._me()
        return self.env["discuss.message"].sudo().search(
            [("room_id", "=", self.id), ("pinned_date", "!=", False)],
            order="pinned_date desc, id desc", limit=100,
        )._payload()  # fmt: skip

    @api.model
    @api.readonly
    @api.tool(listed=True)
    def find_messages(
        self, text: str, room_id: int | None = None, before: int | None = None, limit: int = 30
    ) -> list[dict[str, Any]]:
        """Messages holding every word of ``text``, in the rooms the user is in (or one of
        them), the newest first, each with its ``room`` name."""
        words = tuple(dict.fromkeys(str(text or "").lower().split()))[:10]
        if not words:
            return []
        mine = self.env["discuss.member"].sudo()
        rooms = [row["room_id"] for row in mine.search_read(
            [("user_id", "=", self.env.uid)], ["room_id"])]  # fmt: skip
        if room_id is not None:
            rooms = [room for room in rooms if room == room_id]
        if not rooms:
            return []
        nodes = [Cond("room_id", "in", tuple(rooms)), Matches(words)]
        if before is not None:
            nodes.append(Cond("id", "<", int(before)))
        found = self.env["discuss.message"].sudo()._newest(And(tuple(nodes)), min(int(limit), 100))
        return [{**row, "room": message.room_id.display_name}
                for row, message in zip(found._payload(), found, strict=True)]  # fmt: skip

    @api.tool(confirm=True, listed=True)
    def mark_read(self, message_id: int) -> bool:
        """The user has seen the room up to this message (never back again)."""
        me = self._me()
        if me.last_read_id < int(message_id):
            table = me._sa_table
            me.env.flush_all()
            me.env.cr.execute(
                sa.update(table).where(table.c.id == me.id, table.c.last_read_id < int(message_id))
                .values(last_read_id=int(message_id))
            )  # fmt: skip
            me.invalidate_recordset(["last_read_id"])
            self._tell_users([self.env.uid], "discuss.room/read", {"last_read_id": int(message_id)})
        self.env["mail.inbox"].sudo()._settle_about(self.env.uid, self._name, self.id)
        return True

    def typing(self) -> bool:
        """Tell the others that the user is writing (nothing is stored)."""
        self._me()
        user = self.env.user.sudo()
        self._tell("discuss.room/typing", {"id": self.id, "uid": user.id, "name": user.name})
        return True

    # ------------------------------------------------------------ calls
    def join_call(self, key: str, video: bool = False, ring: bool = True) -> dict[str, Any]:
        """Join the call of the room with this page, which made up ``key``, or begin one: in a
        direct chat the others are then rung (unless ``ring`` is false: a meeting they know of).
        Returns the call, the page's place in it and how to reach the others."""
        self._me()
        room = self.sudo()
        if not room.active:
            raise UserError(_("This room is closed."))
        call = room.env["discuss.call"]._join(room, self.env.uid, key, video, ring)
        mine = call.person_ids.filtered(lambda p: p.user_id.id == self.env.uid)
        return {"call": call._payload()[0], "seat": mine.seat,
                **self.env["discuss.call"].network()}  # fmt: skip

    @api.private
    def _read_until(self, call: Any, message_id: int) -> Any:
        """Whose place moves past the line of a call: who was in it and had read everything."""
        env = self.env
        message, member = env["discuss.message"]._sa_table, env["discuss.member"]._sa_table
        before = (
            sa.select(sa.func.max(message.c.id))
            .where(message.c.room_id == self.id, message.c.id < message_id)
            .scalar_subquery()
        )
        present = call.person_ids.filtered(lambda p: p.joined_date).mapped("user_id")
        return sa.and_(
            member.c.user_id.in_(present.ids), member.c.last_read_id >= sa.func.coalesce(before, 0)
        )

    # ------------------------------------------------------------ posting
    @api.tool(confirm=True, listed=True)
    def post(
        self,
        text: str = "",
        attachment_ids: Sequence[int] | None = None,
        reply_to: int | None = None,
        mention_ids: Sequence[int] | None = None,
        everyone: bool = False,
        records: Sequence[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Post what the user typed (marks: :mod:`modora.addons.discuss.text`), with files
        they uploaded, answering ``reply_to``, mentioning members (or ``everyone``), with
        ``records`` (``[{"model", "id"}]``) shown as cards. Returns the message."""
        self._me()
        files = self.env["sys.attachment"].browse([int(i) for i in attachment_ids or []])
        self._check_files(files)
        return self._post(
            text, attachment_ids=files.ids, reply_to=reply_to, mention_ids=mention_ids or (),
            everyone=everyone, records=records or (),
        )._payload()[0]  # fmt: skip

    @api.private
    def _check_files(self, files: Any) -> None:
        """Only files of one's own that belong to nothing yet can be posted."""
        if len(files) > MAX_FILES:
            raise UserError(_("Send at most {MAX_FILES} files at once.", MAX_FILES=MAX_FILES))
        for file in files.sudo().exists():
            if file.create_uid.id != self.env.uid or file.res_model:
                raise AccessError(_("Only files you uploaded can be sent."))

    @api.private
    def _post(
        self,
        text: str = "",
        *,
        body_html: str | None = None,
        attachment_ids: Iterable[int] = (),
        reply_to: int | None = None,
        mention_ids: Iterable[int] = (),
        everyone: bool = False,
        records: Iterable[Mapping[str, Any]] = (),
        call: Any = None,
    ) -> Any:
        """Post in the room as the current user, a member or not (server code): ``text`` with
        its marks, or ``body_html``; ``call`` is the one it is the line of. A constant number of queries for any number of members.
        Returns the ``discuss.message`` (as superuser)."""
        self.ensure_one()
        room = self.sudo()
        if not room.active:  # (a MissingError when it was deleted)
            raise UserError(_("This room is closed."))
        env = room.env
        text = (text or "").strip()
        files = env["sys.attachment"].browse(list(attachment_ids)).exists()
        found = self._records(text, records)
        if body_html is None and not (text or files or found):
            raise UserError(_("Write something first."))
        if len(text) > MAX_TEXT:
            raise UserError(
                _("Messages are limited to {MAX_TEXT:,} characters.", MAX_TEXT=MAX_TEXT)
            )
        answered = env["discuss.message"].browse(int(reply_to)).exists() if reply_to else None
        if answered and (answered.room_id != room or answered.deleted_date):
            answered = None
        everyone = bool(everyone) and room.kind != "direct"
        mentioned, names = room._mentioned(mention_ids)
        author = self.env.user
        author.sudo().name  # noqa: B018 (read now, not while others wait for their turn)
        now = fields.Datetime.now()
        # one after the other: messages of a room get their ids in the order they appear, so
        # "read up to this one" never skips a message committed later
        env.flush_all()
        env.cr.take_turns("discuss.room", room.id)
        message = env["discuss.message"].create({
            "room_id": room.id, "author_id": author.id, "date": now,
            "text": text if body_html is None else html_to_text(body_html),
            "body": to_html(text, names, everyone) if body_html is None else sanitize_html(body_html),
            "source": body_html is None,
            "reply_to_id": answered.id if answered else False,
            "mentions": mentioned, "everyone": everyone, "call_id": call.id if call else False,
            "attachment_ids": [("set", 0, files.ids)],
            "reference_ids": [("create", 0, {"res_model": model, "res_id": id_})
                              for model, id_ in found],
        })  # fmt: skip
        if files:
            files.write({"res_model": message._name, "res_id": message.id})
        env.flush_all()
        member = env["discuss.member"]._sa_table
        reads = member.c.user_id == author.id
        if call:
            reads = room._read_until(call, message.id)
        env.cr.execute(
            sa.update(member).where(member.c.room_id == room.id, reads)
            .values(last_read_id=message.id)
        )  # fmt: skip
        env["discuss.member"].invalidate_model(["last_read_id"])
        room._notify_mentions(message, mentioned, everyone)
        if room.kind == "direct" and not call:
            room._notify_direct(message, mentioned)
        payload = message._payload()[0]
        room._tell("discuss.message/new", {**payload, "client": env.cr.client})
        return message

    @api.private
    def _mentioned(self, user_ids: Iterable[int]) -> tuple[list[int], dict[int, str]]:
        """The members among ``user_ids``, and their names."""
        ids = sorted({uid for uid in user_ids if type(uid) is int})
        if not ids:
            return [], {}
        members = self.env["discuss.member"].sudo().search(
            [("room_id", "=", self.id), ("user_id", "in", ids), ("user_id.active", "=", True)]
        )  # fmt: skip
        users = members.mapped("user_id")
        return users.ids, {user.id: user.name for user in users}

    @api.private
    def _notify_mentions(self, message: Any, mentioned: list[int], everyone: bool) -> None:
        """Inbox items (and emails, for those who chose them) of the people mentioned; ``@all``
        leaves out who muted the room."""
        self.ensure_one()
        users = dict.fromkeys(mentioned)
        members = self.env["discuss.member"].sudo()
        if everyone:
            for row in members.search_read(
                [("room_id", "=", self.id), ("muted", "=", False), ("user_id.active", "=", True)],
                ["user_id"],
            ):
                users.setdefault(row["user_id"])
        if not users:
            return
        hushed = {
            row["user_id"]
            for row in members.search_read(
                [
                    ("room_id", "=", self.id),
                    ("user_id", "in", list(users)),
                    ("notify", "=", "none"),
                ],
                ["user_id"],
            )
        }
        author = message.author_id
        excerpt = (message.text or "").strip()
        if len(excerpt) > EXCERPT:
            excerpt = excerpt[: EXCERPT - 1].rstrip() + "…"
        name = self.name if self.kind != "direct" else ""
        langs = {user.id: user.lang for user in self.env["auth.user"].sudo().browse(list(users))}
        self.env["mail.inbox"]._notify(
            {
                "user_id": uid, "kind": "mention", "author_id": author.id or False,
                "summary": (
                    _for(langs[uid], "{author} mentioned you in {room}", author=said, room=name)
                    if (said := author.name or _for(langs[uid], "Someone")) and name
                    else _for(langs[uid], "{author} mentioned you", author=said)
                ),
                "body": text_to_html(excerpt), "res_model": self._name, "res_id": self.id,
                "record_name": name or _for(langs[uid], "Direct chat"),
                "url": f"/web/discuss/{self.id}?message={message.id}",
                "push": uid not in hushed,
            }
            for uid in users
        )  # fmt: skip

    @api.private
    def _notify_direct(self, message: Any, mentioned: list[int]) -> None:
        """Tell the devices of the other people of a direct chat (who is mentioned hears of it
        through the inbox)."""
        others = self.env["discuss.member"].sudo().search_read(
            [("room_id", "=", self.id), ("user_id", "not in", [*mentioned, message.author_id.id]),
             ("notify", "=", "all"), ("muted", "=", False), ("user_id.active", "=", True)],
            ["user_id"],
        )  # fmt: skip
        self.env["mail.device"]._tell(message, [row["user_id"] for row in others])

    @api.private
    def _records(
        self, text: str, records: Iterable[Mapping[str, Any]] = ()
    ) -> list[tuple[str, int]]:
        """The records a message shows: those given and those its links open, as far as the
        author may read them (the readers' rights count when a card is shown)."""
        wanted: dict[tuple[str, int], None] = {}
        for row in records:
            if isinstance(row, Mapping) and type(row.get("id")) is int and row.get("model"):
                wanted[str(row["model"]), row["id"]] = None
        found = links(text)
        host = (
            urlsplit(self.env["sys.config"].sudo().get_param("web.base_url") or "").netloc
            if found else ""
        )  # fmt: skip
        for link in found:
            url = urlsplit(link)
            if url.netloc and url.netloc != host:
                continue
            match = RECORD.match(url.path)
            model = self._action_model(match["action"]) if match else None
            if match and model:
                wanted[model, int(match["id"])] = None
        found = []
        for model, id_ in list(wanted)[:10]:
            if model not in self.env.registry:
                continue
            target = self.env[model]
            if target._abstract or target._transient or model.startswith("discuss."):
                continue
            try:
                target.browse(id_).check_access("read")
            except (AccessError, MissingError):
                continue
            if target.browse(id_).exists():
                found.append((model, id_))
        return found

    @api.private
    def _action_model(self, name: str) -> str | None:
        """The model a window action of the client's address opens."""
        actions = self.env["sys.action"].sudo()
        number = name.removeprefix("action-")
        domain = ("id", "=", int(number)) if number.isdigit() else ("path", "=", name)
        return actions.search([("type", "=", "window"), domain], limit=1).res_model or None


def _iso(value: Any) -> str | None:
    return value.isoformat(sep=" ", timespec="seconds") if value else None
