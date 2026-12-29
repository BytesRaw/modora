# SPDX-License-Identifier: Apache-2.0
# pyright: reportAttributeAccessIssue=false
"""Calls in rooms (ARCHITECTURE §9.10): who is in one, whose devices ring, and the messages with
which their browsers find each other. Sound and pictures go directly between the browsers (or
through the relay of the settings), never through the server.

A room has one live call at most. A page joins with a key it made up, follows the bus channel
``discuss.call:<user>:<key>`` and gets there what the browsers of the others send it
(:meth:`DiscussCall.signal`): these messages hold network addresses, so nobody else can follow
the channel, and they are deleted when the call ends.

Every change of who is in a call also writes the call itself (:meth:`DiscussCall._changed`), so
two changes at the same moment run one after the other.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import time
from collections.abc import Collection, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any

import sqlalchemy as sa

from modora import _, _for
from modora.addons.base.models.sys_privacy import EXPORT_LIMIT
from modora.db.errors import SerializationFailure
from modora.exceptions import AccessError, UserError, ValidationError
from modora.orm import api, fields, models
from modora.tools import json

LIMIT = 4
"""People in one call: each sends their sound and picture to every other one."""
RING = timedelta(seconds=45)
SILENT = timedelta(seconds=45)
"""A page says every 15 seconds that it is still in the call; one not heard of for this long is
gone (the browser crashed, or the network did not come back)."""
WATCH = timedelta(seconds=60)
MAX_SIGNAL = 60_000
"""Characters of one message between two browsers."""
CREDENTIAL_TTL = 6 * 3600
"""Seconds a name and password for the relay work: longer than calls last."""

LIVE = ("ringing", "open")
STATES = [("ringing", "Ringing"), ("open", "Open"), ("ended", "Ended"), ("missed", "Missed")]
PERSON_STATES = [
    ("ringing", "Ringing"),
    ("joined", "In the call"),
    ("left", "Left"),
    ("declined", "Declined"),
    ("missed", "Missed"),
]

RELAY_PARAM = "discuss.relay_servers"
RELAY_USER_PARAM = "discuss.relay_user"
RELAY_SECRET_PARAM = "discuss.relay_secret"
RELAY_ONLY_PARAM = "discuss.relay_only"

CHANNEL = "discuss.call:"
_KEY = re.compile(r"[0-9a-zA-Z-]{16,64}")
_SERVER = re.compile(
    r"(stuns?|turns?):(\[[0-9a-f:.]+\]|[a-z0-9.-]+)(:\d{1,5})?(\?transport=(udp|tcp))?", re.I
)


def call_channel(user_id: int, key: str) -> str:
    """The bus channel of one page in a call."""
    return f"{CHANNEL}{user_id}:{key}"


def own_channel(uid: int, channel: str) -> bool:
    """Whether ``channel`` is of a page of this user."""
    prefix = call_channel(uid, "")
    return channel.startswith(prefix) and bool(_KEY.fullmatch(channel[len(prefix) :]))


def server_list(text: str | None) -> list[str]:
    """The addresses in a setting, separated by commas or spaces; ``ValueError`` names one that
    is none."""
    found = [part for part in re.split(r"[\s,]+", text or "") if part]
    for address in found:
        if not _SERVER.fullmatch(address):
            raise ValueError(address)
        if address.lower().startswith("stun") and "?" in address:
            raise ValueError(address)  # browsers refuse the whole list for it
    return found


def relay_credential(secret: str, uid: int, now: float | None = None) -> tuple[str, str]:
    """A name and password for the relay that work for :data:`CREDENTIAL_TTL` (the shared
    secret scheme of TURN servers: the name is when it ends)."""
    name = f"{int(now if now is not None else time.time()) + CREDENTIAL_TTL}:{uid}"
    digest = hmac.new(secret.encode(), name.encode(), hashlib.sha1).digest()
    return name, base64.b64encode(digest).decode()


def duration(seconds: float) -> str:
    """``40 seconds``, ``12 minutes``, ``1 h 05 min``."""
    seconds = max(0, round(seconds))
    if seconds < 60:
        return f"{seconds} second{'s' if seconds != 1 else ''}"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} minute{'s' if minutes != 1 else ''}"
    return f"{minutes // 60} h {minutes % 60:02d} min"


class DiscussCall(models.Model):
    _name = "discuss.call"
    _description = "Call"
    _order = "id desc"
    _rec_name = "state"
    _log_access = False
    _follow_changes = False

    room_id = fields.Many2one("discuss.room", string="Room", required=True, ondelete="cascade",
                              index=True)  # fmt: skip
    user_id = fields.Many2one("auth.user", string="Started by", ondelete="set null", index=True)
    state = fields.Selection(STATES, required=True, default="ringing")
    video = fields.Boolean(help="It began with pictures.")
    waits = fields.Boolean(help="Nobody's devices ring, and it goes on with one person in it: "
                           "the others join when they like.")  # fmt: skip
    start_date = fields.Datetime(required=True, default=fields.Datetime.now)
    answered_date = fields.Datetime(help="When the second person came.")
    end_date = fields.Datetime()
    sharing_id = fields.Many2one("auth.user", string="Shares their screen", ondelete="set null")
    seats = fields.Integer(default=0, help="The number given to who joined last.")
    version = fields.Integer(default=0, help="Counts the changes: pages drop older news.")
    person_ids = fields.One2many("discuss.call.person", "call_id", string="People")

    _one_live = models.UniqueIndex("room_id", where="state IN ('ringing', 'open')",
                                   message="There is a call in this room already.")  # fmt: skip

    # ------------------------------------------------------------ what pages see
    @api.private
    def _payload(self) -> list[dict[str, Any]]:
        """The calls as clients show them, in a constant number of queries. Times are seconds
        from now, so that the clocks of the devices do not matter."""
        now = fields.Datetime.now()
        return [
            {
                "id": call.id, "room_id": call.room_id.id, "state": call.state,
                "version": call.version, "video": bool(call.video), "waits": bool(call.waits),
                "by": {"id": call.user_id.id, "name": call.user_id.name} if call.user_id else None,
                "seconds": _seconds(call.answered_date, call.end_date or now),
                "sharing": call.sharing_id.id or None,
                "people": [p._shown(now) for p in call.person_ids._in_order()],
                "limit": LIMIT,
            }
            for call in self.sudo()
        ]  # fmt: skip

    @api.private
    def _line(self) -> dict[str, Any]:
        """What the message of a call says of it."""
        return {
            "state": self.state, "video": bool(self.video),
            "seconds": _seconds(self.answered_date, self.end_date),
            "people": [p.user_id.id for p in self.person_ids._in_order() if p.joined_date],
        }  # fmt: skip

    @api.private
    def _live(self, room_ids: Collection[int]) -> dict[int, dict[str, Any]]:
        """The live calls of these rooms, by room. One whose people are all silent is left out:
        it is ended by the next one who looks closer (:meth:`_tidy`)."""
        calls = self.sudo().search([("room_id", "in", list(room_ids)), ("state", "in", LIVE)])
        since = fields.Datetime.now() - 2 * SILENT
        calls = calls.filtered(
            lambda call: any(p.state == "joined" and p.seen_date >= since for p in call.person_ids)
        )
        return {call["room_id"]: call for call in calls._payload()}

    # ------------------------------------------------------------ joining and leaving
    @api.private
    def _join(self, room: Any, uid: int, key: str, video: bool, ring: bool) -> Any:
        """Put the page ``key`` of a member into the call of ``room``, which begins when there is
        none; returns the call (all as superuser)."""
        if not isinstance(key, str) or not _KEY.fullmatch(key):
            raise UserError(_("A page joins with a key of its own."))
        call = self.search([("room_id", "=", room.id), ("state", "in", LIVE)], limit=1)
        if call:
            call._tidy()
        if not call or call.state not in LIVE:
            call = self._begin(room, uid, video, ring)
        me = call.person_ids.filtered(lambda p: p.user_id.id == uid)
        others = call.person_ids.filtered(lambda p: p.state == "joined") - me
        if len(others) >= LIMIT:
            raise UserError(_("This call is full: {LIMIT} people are in it.", LIMIT=LIMIT))
        now = fields.Datetime.now()
        call.seats += 1
        values = {"state": "joined", "key": key, "seat": call.seats, "joined_date": now,
                  "seen_date": now}  # fmt: skip
        if not me:
            call.person_ids.create({"call_id": call.id, "user_id": uid, **values})
        else:
            if me.state == "joined" and me.key != key:  # goes on with it on another device
                me._forget()
                self.env["sys.bus"]._send(
                    call_channel(uid, me.key), "discuss.call/moved", {"id": call.id}
                )
            rang = me.state == "ringing"
            me.write(values)
            if rang:
                call._push_over([uid], None)
        call._changed()
        return call

    @api.private
    def _begin(self, room: Any, uid: int, video: bool, ring: bool) -> Any:
        """A new call. In a direct chat small enough for one the others are rung; elsewhere
        people see that there is one and join."""
        members = room.member_ids.filtered(lambda m: m.user_id.active).mapped("user_id")
        others = [user.id for user in members if user.id != uid]
        direct = room.kind == "direct"
        if direct and not others:
            raise UserError(_("There is nobody else in this chat."))
        rings = ring and direct and len(others) < LIMIT
        self.env.flush_all()
        try:
            with self.env.cr.savepoint():
                call = self.create({
                    "room_id": room.id, "user_id": uid, "video": bool(video), "waits": not rings,
                    "state": "ringing" if rings else "open",
                })  # fmt: skip
                self.env.flush_all()
        except ValidationError as exc:
            # somebody else called in this moment: run again, and join theirs
            raise SerializationFailure("another call began in this room") from exc
        if rings:
            call._ring(others, uid)
        # ends the ringing, and the call when everybody's browser is gone
        call.with_delay(eta=RING + timedelta(seconds=5), description="Look after a call")._watch()
        return call

    @api.private
    def _mine(self, key: str) -> tuple[Any, Any]:
        """This call and the place of the page ``key`` of the current user in it (as superuser);
        an :class:`AccessError` when it is not, or no longer, in the call."""
        self.ensure_one()
        call = self.sudo().exists()
        me = call.person_ids.filtered(
            lambda p: p.user_id.id == self.env.uid and p.state == "joined" and p.key == key
        )
        if not me or call.state not in LIVE:
            raise AccessError(_("You are not in this call."))
        return call, me

    def leave(self, key: str) -> bool:
        """The page of the current user hangs up (nothing happens when it is out already)."""
        try:
            call, me = self._mine(key)
        except AccessError:
            return True
        me.write({"state": "left"})
        me._forget()
        call._changed()
        return True

    def decline(self) -> bool:
        """The current user does not answer: all their devices stop ringing."""
        self.ensure_one()
        call = self.sudo().exists()
        me = call.person_ids.filtered(
            lambda p: p.user_id.id == self.env.uid and p.state == "ringing"
        )
        if me:
            me.write({"state": "declined"})
            call._push_over([self.env.uid], None)
            call._changed()
        return True

    def stay(self, key: str) -> dict[str, Any]:
        """Said every 15 seconds by a page in the call; returns the call as it is."""
        call, me = self._mine(key)
        me.write({"seen_date": fields.Datetime.now()})
        call._tidy()
        return call._payload()[0]

    def ring(self, key: str, user_ids: Sequence[int]) -> bool:
        """Someone in the call has other members of the room rung."""
        call, _me = self._mine(key)
        joined = call.person_ids.filtered(lambda p: p.state == "joined").mapped("user_id").ids
        wanted = call.room_id.member_ids.filtered(
            lambda m: m.user_id.id in set(user_ids) and m.user_id.active
        ).mapped("user_id")  # fmt: skip
        wanted = [uid for uid in wanted.ids if uid not in joined]
        if len(joined) + len(wanted) > LIMIT:
            raise UserError(_("A call has at most {LIMIT} people.", LIMIT=LIMIT))
        if wanted:
            call._ring(wanted, self.env.uid)
            call._changed()
        return True

    def share(self, key: str, on: bool) -> bool:
        """The page shares its screen from now on, or no longer: one person at a time."""
        call, _me = self._mine(key)
        uid = self.env.uid
        if on and call.sharing_id and call.sharing_id.id != uid:
            raise UserError(_("{sharing_id} is sharing already.", sharing_id=call.sharing_id.name))
        if bool(on) != (call.sharing_id.id == uid):
            call.sharing_id = uid if on else False
            call._changed()
        return True

    # ------------------------------------------------------------ between two browsers
    def signal(self, key: str, to: int, seat: int, data: Mapping[str, Any]) -> bool:
        """Hand ``data`` (a session description, network addresses) to the page of another
        person in the call. False when that page is not in it any more."""
        call, me = self._mine(key)
        if not isinstance(data, Mapping) or len(json.dumps(dict(data))) > MAX_SIGNAL:
            raise UserError(_("This cannot be sent to the others in a call."))
        them = call.person_ids.filtered(
            lambda p: p.user_id.id == to and p.state == "joined" and p.seat == seat
        )
        if not them:
            return False
        self.env["sys.bus"].sudo()._send(
            call_channel(them.user_id.id, them.key), "discuss.call/signal",
            {"id": call.id, "from": me.user_id.id, "seat": me.seat, "data": dict(data)},
        )  # fmt: skip
        return True

    @api.model
    @api.readonly
    def network(self) -> dict[str, Any]:
        """How browsers find each other: the servers of the settings with a name and password
        that work for a few hours, and whether everything goes through the relay."""
        if not self.env.user.sudo().has_group("base.group_user"):
            raise AccessError(_("Calls are for the users of this database."))
        config = self.env["sys.config"].sudo()
        try:
            found = server_list(config.get_param(RELAY_PARAM))
        except ValueError:  # written around the settings
            found = []
        servers: list[dict[str, Any]] = []
        stun = [address for address in found if address.lower().startswith("stun")]
        relays = [address for address in found if address not in stun]
        if stun:
            servers.append({"urls": stun})
        if relays:
            secret = config.get_param(RELAY_SECRET_PARAM) or ""
            name = config.get_param(RELAY_USER_PARAM) or ""
            if not name:
                name, secret = relay_credential(secret, self.env.uid)
            servers.append({"urls": relays, "username": name, "credential": secret})
        only = bool(relays) and config.get_param(RELAY_ONLY_PARAM) == "True"
        return {"servers": servers, "relay": bool(relays), "relay_only": only, "limit": LIMIT}

    # ------------------------------------------------------------ what follows from a change
    @api.private
    def _ring(self, user_ids: Sequence[int], by: int) -> None:
        """Have the devices of these people ring."""
        self.ensure_one()
        now = fields.Datetime.now()
        known = {p.user_id.id: p for p in self.person_ids}
        values = {"state": "ringing", "rung_date": now, "rung_by_id": by}
        for uid in user_ids:
            if uid in known:
                known[uid].write(values)
        new = [
            {"call_id": self.id, "user_id": uid, **values} for uid in user_ids if uid not in known
        ]
        if new:
            self.person_ids.create(new)
        self._to_devices(user_ids)._push_ring(list(user_ids))

    @api.private
    def _tidy(self) -> bool:
        """Take out who was not heard of for :data:`SILENT` and stop what rang for
        :data:`RING`; returns whether that changed anything."""
        self.ensure_one()
        now = fields.Datetime.now()
        silent = self.person_ids.filtered(
            lambda p: p.state == "joined" and p.seen_date < now - SILENT
        )
        unanswered = self.person_ids.filtered(
            lambda p: p.state == "ringing" and p.rung_date <= now - RING
        )
        if not (silent or unanswered):
            return False
        if silent:
            silent.write({"state": "left"})
            silent._forget()
        self._missed(unanswered)
        self._changed()
        return True

    @api.private
    def _missed(self, people: Any) -> None:
        """These people did not answer: it waits in their inbox, unless they muted the room."""
        if not people:
            return
        people.write({"state": "missed"})
        room = self.room_id
        hushed = self._hushed(people.mapped("user_id").ids)
        name = room.name if room.kind != "direct" else ""
        items = []
        for person in people:
            caller = person.rung_by_id
            lang = person.user_id.lang
            missed = (_for(lang, "Missed call from {caller}", caller=caller.name) if caller.name
                      else _for(lang, "Missed call"))  # fmt: skip
            self._push_over([person.user_id.id], missed)
            if person.user_id.id in hushed:
                continue
            items.append({
                "user_id": person.user_id.id, "kind": "call", "author_id": caller.id or False,
                "summary": missed,
                "res_model": room._name, "res_id": room.id,
                "record_name": name or _for(lang, "Direct chat"), "url": f"/web/discuss/{room.id}",
            })  # fmt: skip
        self.env["mail.inbox"]._notify(items)

    @api.private
    def _changed(self) -> None:
        """After people came or went: the state the call is in now, told to the room."""
        self.ensure_one()
        self.env.flush_all()
        people = self.person_ids
        joined = people.filtered(lambda p: p.state == "joined")
        ringing = people.filtered(lambda p: p.state == "ringing")
        now = fields.Datetime.now()
        values: dict[str, Any] = {"version": self.version + 1}
        if self.sharing_id and self.sharing_id not in joined.mapped("user_id"):
            values["sharing_id"] = False
        if len(joined) > 1:
            values["state"] = "open"
            if not self.answered_date:
                values["answered_date"] = now
        over = not joined or (len(joined) == 1 and not self.waits and not ringing)
        if over:
            self._missed(ringing)
            joined.write({"state": "left"})
            answered = bool(self.answered_date) or self.waits
            values.update(state="ended" if answered else "missed", end_date=now, sharing_id=False)
        self.write(values)
        if over:
            self._forget_signals()
            self._post_line()
        self.env.flush_all()
        self.room_id._tell("discuss.call/changed", self._payload()[0])

    @api.private
    def _post_line(self) -> None:
        """What stays of the call in the room: a line with its length, or that it was missed.
        Who took part has nothing new to read."""
        if self.waits and not self.answered_date:
            return  # one person alone
        author = self.user_id
        if not author or not self.room_id.active:
            return
        text = "Missed call"
        if self.state == "ended":
            text = f"Call, {duration(_seconds(self.answered_date, self.end_date) or 0)}"
        self.room_id.with_user(author)._post(text, call=self)

    @api.private
    def _watch(self) -> None:
        """A job that comes back until the call has ended, then forgets what is left of it."""
        call = self.sudo().exists()
        if not call:
            return
        live = call.state in LIVE
        if live:
            call._tidy()
            call.with_delay(eta=WATCH, description="Look after a call")._watch()
        else:
            # one more time: a message may have been on its way when the call ended
            call._forget_signals()
            call.person_ids.write({"key": False})

    @api.private
    def _forget_signals(self) -> None:
        self.person_ids._forget()

    @api.private
    def _gone(self, room: Any, user_ids: Collection[int] | None = None) -> None:
        """These members left the room (or, without any, it was closed): so they did its call."""
        call = self.sudo().search([("room_id", "=", room.id), ("state", "in", LIVE)], limit=1)
        people = call.person_ids.filtered(
            lambda p: (
                p.state in ("joined", "ringing") and (user_ids is None or p.user_id.id in user_ids)
            )
        )
        if people:
            people._forget()
            people.write({"state": "left"})
            call._changed()

    # ------------------------------------------------------------ devices
    @api.private
    def _hushed(self, user_ids: Collection[int]) -> set[int]:
        """Those of these people who want to hear nothing of the room."""
        rows = self.env["discuss.member"].sudo().search_read(
            [("room_id", "=", self.room_id.id), ("user_id", "in", list(user_ids)),
             "|", ("muted", "=", True), ("notify", "=", "none")], ["user_id"],
        )  # fmt: skip
        return {row["user_id"] for row in rows}

    @api.private
    def _to_devices(self, user_ids: Sequence[int]) -> Any:
        """This call in a job, ahead of the others: a call cannot wait. Without any device to
        tell, an empty recordset, whose ``_push_…`` methods do nothing."""
        devices = self.env["mail.device"].sudo()
        if not devices.search_count([("user_id", "in", list(user_ids))]):
            return self.browse()
        return self.with_delay(queue="mail", priority=1, max_retries=1, description="Ring devices")

    @api.private
    def _push_ring(self, user_ids: list[int]) -> int:
        """Ring the devices of who has not answered yet (a job)."""
        call = self.sudo().exists()
        if not call or call.state not in LIVE:
            return 0
        waiting = call.person_ids.filtered(
            lambda p: p.state == "ringing" and p.user_id.id in user_ids
        )
        hushed = call._hushed(waiting.mapped("user_id").ids)
        room = call.room_id
        return self.env["mail.device"]._send(
            {
                "user_id": p.user_id.id, "kind": "call", "tag": f"call-{call.id}", "ring": True,
                "who": _for(lang, "{caller} is calling you",
                            caller=p.rung_by_id.name or _for(lang, "Someone")),
                "vague": _for(lang, "Somebody is calling you."),
                "title": p.rung_by_id.name or _for(lang, "Call"),
                "body": (_for(lang, "is calling you in {room}", room=room.name)
                         if room.kind != "direct" else _for(lang, "is calling you")),
                "url": f"/web/discuss/{room.id}?call=1",
            }
            for p in waiting if p.user_id.id not in hushed for lang in (p.user_id.lang,)
        )  # fmt: skip

    @api.private
    def _push_over(self, user_ids: list[int], missed: str | None) -> None:
        """The devices of these people stop ringing; ``missed`` stays to be read."""
        self._to_devices(user_ids)._push_stop(user_ids, missed)

    @api.private
    def _push_stop(self, user_ids: list[int], missed: str | None) -> int:
        """What rang is replaced (a job)."""
        call = self.sudo().exists()
        if not call:
            return 0
        hushed = call._hushed(user_ids)
        langs = {user.id: user.lang for user in self.env["auth.user"].sudo().browse(user_ids)}
        return self.env["mail.device"]._send(
            {
                "user_id": uid, "kind": "call", "tag": f"call-{call.id}", "over": not missed,
                "who": missed or _for(langs[uid], "The call was answered"),
                "vague": _for(langs[uid], "You had a call."),
                "title": missed or _for(langs[uid], "Call"),
                "body": "" if missed else _for(langs[uid], "It does not ring any more."),
                "url": f"/web/discuss/{call.room_id.id}",
            }
            for uid in user_ids if uid not in hushed
        )  # fmt: skip

    # ------------------------------------------------------------ retention and privacy
    @api.private
    def _gc(self, kind: str, limit: datetime) -> int:
        """Delete the calls of rooms of this kind that ended before ``limit``."""
        old = self.sudo().search([("room_id.kind", "=", kind), ("end_date", "<", limit)])
        old.unlink()
        return len(old)

    @api.private
    def _export_references(self, model_name: str, ids: list[int]) -> list[dict[str, Any]]:
        """The calls the users behind these contacts were in."""
        if model_name != "contact.contact":
            return []
        users = self.env["auth.user"].sudo().with_context(active_test=False).search(
            [("contact_id", "in", ids)]
        )  # fmt: skip
        if not users:
            return []
        found = self.env["discuss.call.person"].sudo().search(
            [("user_id", "in", users.ids)], limit=EXPORT_LIMIT
        )  # fmt: skip
        if not found:
            return []
        return [{
            "model": self._name, "description": self._description, "field": "person_ids",
            "records": [
                [p.call_id.id, f"{p.call_id.start_date.isoformat(sep=' ')}: "
                               f"{dict(PERSON_STATES)[p.state].lower()}"]
                for p in found
            ],
        }]  # fmt: skip


class DiscussCallPerson(models.Model):
    _name = "discuss.call.person"
    _description = "Person in a call"
    _order = "id"
    _rec_name = "user_id"
    _log_access = False
    _follow_changes = False

    call_id = fields.Many2one("discuss.call", string="Call", required=True, ondelete="cascade")
    user_id = fields.Many2one("auth.user", string="User", required=True, ondelete="cascade",
                              index=True)  # fmt: skip
    state = fields.Selection(PERSON_STATES, required=True, default="joined")
    seat = fields.Integer(help="Counts up with each page that joins: of two pages the later one "
                          "begins to connect.")  # fmt: skip
    key = fields.Char(private=True, copy=False, help="Of the page that is in the call.")
    rung_date = fields.Datetime()
    rung_by_id = fields.Many2one("auth.user", string="Rung by", ondelete="set null")
    joined_date = fields.Datetime()
    seen_date = fields.Datetime(help="When their page last said that it is there.")

    _once = models.UniqueIndex("call_id", "user_id")

    @api.private
    def _in_order(self) -> Any:
        """These people as they came; who was only rung comes last."""
        return self.sorted(lambda p: (not p.seat, p.seat or 0, p.id))

    @api.private
    def _shown(self, now: datetime) -> dict[str, Any]:
        """One person as clients show them; ``left``: seconds their devices still ring."""
        rung = _seconds(self.rung_date, now) if self.state == "ringing" else None
        return {
            "id": self.user_id.id, "name": self.user_id.name, "state": self.state,
            "seat": self.seat, "by": self.rung_by_id.name or None,
            "left": None if rung is None else max(0, round(RING.total_seconds()) - rung),
        }  # fmt: skip

    @api.private
    def _forget(self) -> None:
        """Empty what other browsers sent to these pages: it holds network addresses. The rows
        stay until the bus cleans up: SQLite gives the number of a deleted last row to the next
        message, which pages would then take for one they have seen."""
        channels = [call_channel(p.user_id.id, p.key) for p in self if p.key]
        if channels:
            table = self.env["sys.bus"]._sa_table
            empty = {"type": "discuss.call/forgotten", "payload": None}
            self.env.cr.execute(
                sa.update(table).where(table.c.channel.in_(channels)).values(message=empty)
            )


def _seconds(start: datetime | None, end: datetime | None) -> int | None:
    if not start or not end:
        return None
    return max(0, round((end - start).total_seconds()))
