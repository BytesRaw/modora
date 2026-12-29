# SPDX-License-Identifier: Apache-2.0
# pyright: reportAttributeAccessIssue=false
"""Notifications on the devices of a user while Modora is closed there (Web Push, ARCHITECTURE
§10.4).

A device is a browser that let Modora notify its user. It belongs to the session it was added
in: signing out, a new password or a session that ran out end it too. Users choose what is
sent (:meth:`MailDevice._push_kinds`) and how much of it may be read on a locked screen
(``auth.user.push_text``); nothing is sent in their quiet hours.

What wants to tell somebody calls :meth:`MailDevice._tell`: a job then calls the ``_push``
method of the records, which says what is still worth telling (:meth:`MailDevice._send`).
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

from modora import _, _for
from modora.exceptions import AccessError, UserError, ValidationError
from modora.orm import api, fields, models
from modora.tools import json, webpush

_logger = logging.getLogger(__name__)

KEY_PARAM = "mail.push_private_key"
HOSTS_PARAM = "mail.push_hosts"
"""More push services than the browsers' own (host names separated by commas)."""
ADDRESS_PARAM = "mail.push_address"
"""Where the first device was added: names the server to push services without a web address in
the settings."""
MAX_DEVICES = 20
"""Of one user; a new one takes the place of the oldest."""
WAIT = timedelta(minutes=1)
"""Who has Modora in front of them sees it there: their devices are told when it still waits
after this."""
TRIES = 5
RING_TTL = 40
"""Seconds a push service keeps a ringing for a device it cannot reach: later nobody waits."""
MAX_TITLE, MAX_BODY = 120, 240

TEXTS = [("all", "Who and what"), ("who", "Only who"), ("none", "Only that there is something")]


def _short(text: str, size: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= size else text[: size - 1].rstrip() + "…"


class MailDevice(models.Model):
    _name = "mail.device"
    _description = "Device told of news"
    _order = "id"

    name = fields.Char(required=True, help="The browser and the system it runs on.")
    user_id = fields.Many2one("auth.user", string="User", required=True, ondelete="cascade",
                              index=True)  # fmt: skip
    session_id = fields.Many2one("sys.session", string="Session", required=True,
                                 ondelete="cascade", index=True)  # fmt: skip
    endpoint = fields.Char(private=True, required=True, copy=False)
    p256dh = fields.Char(private=True, required=True, copy=False)
    auth = fields.Char(private=True, required=True, copy=False)
    last_sent = fields.Datetime(readonly=True, copy=False)

    _endpoint_unique = models.UniqueIndex("endpoint")

    # ------------------------------------------------------------ the user's own devices
    @api.private
    def _push_kinds(self) -> list[tuple[str, str]]:
        """What is sent to devices, for the user to choose from (modules add theirs)."""
        return [
            ("mention", _("Mentions")),
            ("activity", _("Activities given to you or due")),
        ]

    @api.model
    def overview(self) -> dict[str, Any]:
        """The current user's devices and choices, and the key browsers subscribe with."""
        user = self.env.user.sudo()
        off = set(user.push_off or [])
        here = self.env.context.get("session_id")
        return {
            "key": webpush.public_key(self._private_key()),
            "text": user.push_text or "all",
            "texts": [{"value": value, "label": label} for value, label in TEXTS],
            "kinds": [{"name": name, "label": label, "on": name not in off}
                      for name, label in self._push_kinds()],
            "devices": [{"id": device.id, "name": device.name, "here": device.session_id.id == here}
                        for device in self.sudo().search([("user_id", "=", user.id)])],
        }  # fmt: skip

    @api.model
    def register(self, subscription: Mapping[str, Any], name: str = "") -> int:
        """Tell the user on the browser this session runs in, from now on; ``subscription`` is
        what it gave (``PushSubscription.toJSON()``). Returns the id of the device."""
        session = self.env.context.get("session_id")
        if not session:
            raise AccessError(_("Only a browser that is signed in can be told of news."))
        keys = subscription.get("keys") if isinstance(subscription, Mapping) else None
        given = {
            "endpoint": subscription.get("endpoint") if keys else None,
            "p256dh": keys.get("p256dh") if isinstance(keys, Mapping) else None,
            "auth": keys.get("auth") if isinstance(keys, Mapping) else None,
        }
        try:
            if not all(isinstance(value, str) and value for value in given.values()):
                raise ValueError("incomplete")
            webpush.check_endpoint(given["endpoint"], self._more_hosts())
            webpush.encrypt(b"", given["p256dh"], given["auth"])  # the keys are usable
        except ValueError as exc:
            raise ValidationError(
                _("This browser's subscription cannot be used: {exc}.", exc=exc)
            ) from exc
        self._remember_address()
        own = self.sudo()
        values = {**given, "user_id": self.env.uid, "session_id": session,
                  "name": _short(str(name), 80) or "Browser"}  # fmt: skip
        known = own.search([("endpoint", "=", given["endpoint"])])
        if known and known.user_id.id == self.env.uid:
            if any(known[key] != value for key, value in given.items()) or (
                known.session_id.id != session or known.name != values["name"]
            ):
                known.write(values)
            return known.id
        known.unlink()  # somebody else used this browser before
        others = own.search([("user_id", "=", self.env.uid)])
        # one session is one browser: an earlier subscription of it is out of date
        old = others.filtered(lambda device: device.session_id.id == session)
        rest = others - old
        (old | rest[: max(0, len(rest) - MAX_DEVICES + 1)]).unlink()
        return own.create(values).id

    @api.model
    def unregister(self, endpoint: str) -> bool:
        """Stop telling the current user on the browser with this subscription."""
        self.sudo().search(
            [("endpoint", "=", str(endpoint)), ("user_id", "=", self.env.uid)]
        ).unlink()
        return True

    def test(self) -> bool:
        """Send a notification to these devices of the current user now."""
        own = self.sudo().filtered(lambda device: device.user_id.id == self.env.uid)
        if not own:
            raise UserError(_("This device is not on your list any more."))
        said = {"title": "Modora", "body": _("Notifications reach this device."), "url": "/web"}
        own.with_delay(queue="mail", priority=5, description="Test notification")._deliver(
            [[self.env.uid, said]]
        )
        return True

    # ------------------------------------------------------------ sending
    @api.private
    def _private_key(self) -> str:
        """The key this database signs with, made the first time. A new one ends every
        subscription, so it is never changed."""
        config = self.env["sys.config"].sudo()
        key = config.get_param(KEY_PARAM)
        if not key:
            key = webpush.new_key()
            config.set_param(KEY_PARAM, key)
        return key

    @api.private
    def _more_hosts(self) -> list[str]:
        value = self.env["sys.config"].sudo().get_param(HOSTS_PARAM) or ""
        return [host.strip().lower() for host in value.split(",") if host.strip()]

    @api.private
    def _remember_address(self) -> None:
        """Keep the address a device is added at. Browsers have subscriptions on secure pages
        only, so it is https also when a proxy in front does not say so."""
        config = self.env["sys.config"].sudo()
        if config.get_param("web.base_url") or config.get_param(ADDRESS_PARAM):
            return
        address = urlsplit(self.env.user._base_url())
        if "." in (address.hostname or "") and not address.hostname.replace(".", "").isdigit():
            config.set_param(ADDRESS_PARAM, f"https://{address.netloc}")

    @api.private
    def _subject(self) -> str:
        """How a push service reaches who runs this server. Apple's refuses every message of a
        sender it takes for a local one (``@localhost``)."""
        config = self.env["sys.config"].sudo()
        for name in ("web.base_url", ADDRESS_PARAM):
            base = (config.get_param(name) or "").rstrip("/")
            if base.startswith("https://"):
                return base
        from email.utils import parseaddr

        return f"mailto:{parseaddr(self.env['mail.message'].sudo()._default_sender())[1]}"

    @api.private
    def _tell(self, records: Any, user_ids: Iterable[int]) -> None:
        """Have the devices of these users told of ``records`` (their ``_push(user_ids)`` is
        called by a job): at once, or after :data:`WAIT` for who is looking at Modora. One query
        when none of them has a device."""
        ids = sorted(set(user_ids))
        if not ids or not records:
            return
        found = self.sudo().search_read([("user_id", "in", ids)], ["user_id"])
        told = {row["user_id"] for row in found}
        if not told:
            return
        here = self.env["sys.presence"]._looking(told)
        for group, eta in ((told - here, None), (here, WAIT)):
            if group:
                records.sudo().with_delay(
                    queue="mail", priority=5, eta=eta, description="Notify devices"
                )._push(sorted(group))

    @api.private
    def _send(self, news: Iterable[Mapping[str, Any]]) -> int:
        """Send ``news`` to the devices of their users, as far as these want it (in a job). Each
        has ``user_id``, ``kind`` (:meth:`_push_kinds`), ``who`` (a line without what it is
        about), ``title`` and ``body``, ``url``, and ``tag`` (a later one replaces the one shown
        before). ``ring``: somebody waits for an answer now; ``over``: they do not any more, so
        what was shown goes away; ``vague`` is said to who wants to read nothing else. Returns
        how many devices were told."""
        news = list(news)
        users = self.env["auth.user"].sudo().browse(sorted({one["user_id"] for one in news}))
        wanting = {user.id: user for user in users if user.active and not user._is_quiet()}
        news = [one for one in news
                if (user := wanting.get(one["user_id"])) and one["kind"] not in (user.push_off or [])]  # fmt: skip
        if not news:
            return 0
        unread = {
            row["user_id"]: row["__count"]
            for row in self.env["mail.inbox"].sudo().read_group(
                [("user_id", "in", sorted({one["user_id"] for one in news})),
                 ("is_read", "=", False)], ["user_id"], ["__count"])
        }  # fmt: skip
        messages: list[list[Any]] = []
        for one in news:
            uid = one["user_id"]
            text = wanting[uid].push_text or "all"
            said = {
                "url": one.get("url") or "/web",
                "tag": one["tag"],
                "unread": unread.get(uid, 0),
            }
            if text == "all":
                said["title"] = _short(one["title"], MAX_TITLE)
                said["body"] = _short(one.get("body") or "", MAX_BODY)
            elif text == "who":
                said.update(title="Modora", body=_short(one["who"], MAX_BODY))
            else:
                vague = one.get("vague") or _for(
                    wanting[uid].lang, "There is something new for you."
                )
                said.update(title="Modora", body=vague)
            said.update({key: True for key in ("ring", "over") if one.get(key)})
            messages.append([uid, said])
        return self.sudo().search([("user_id", "in", list(wanting))])._deliver(messages)

    @api.private
    def _deliver(self, messages: list[list[Any]], tried: int = 0) -> int:
        """Send these devices the ``messages`` (``[user id, what is said]``) of their users. A
        device that is gone is deleted; when its push service has no time, the message is tried
        again later, there alone. Returns how many were taken."""
        now = fields.Datetime.now()
        devices = self.sudo().exists().filtered(lambda device: device.session_id.expires_at > now)
        # read before the calls: the database is not used while a push service is asked
        private, subject, hosts = self._private_key(), self._subject(), self._more_hosts()
        addresses: dict[int, list[tuple[int, webpush.Subscription]]] = {}
        for device in devices:
            addresses.setdefault(device.user_id.id, []).append(
                (device.id, webpush.Subscription(device.endpoint, device.p256dh, device.auth))
            )
        if not addresses:
            return 0
        told: list[int] = []
        gone: set[int] = set()
        later: list[tuple[int, list[Any]]] = []
        with self.env.cr.outside():
            for uid, said in messages:
                for id_, subscription in addresses.get(uid, ()):
                    if id_ in gone:
                        continue
                    try:
                        webpush.send(subscription, json.dumps(said), private=private,
                                     subject=subject, more_hosts=hosts,
                                     ttl=RING_TTL if said.get("ring") else webpush.TTL)  # fmt: skip
                        told.append(id_)
                    except webpush.Gone:
                        gone.add(id_)
                    except webpush.PushError as exc:
                        _logger.warning("push to device %s failed: %s", id_, exc)
                        if exc.retry and tried + 1 < TRIES and not said.get("ring"):
                            later.append((id_, [uid, said]))
        devices = self.sudo()
        devices.browse(sorted(gone)).exists().unlink()
        devices.browse(sorted(set(told))).exists().write({"last_sent": now})
        for id_, message in later:
            devices.browse(id_).with_delay(
                queue="mail", priority=20, eta=timedelta(seconds=30 * 4**tried),
                description="Notify a device again",
            )._deliver([message], tried + 1)  # fmt: skip
        return len(told)
