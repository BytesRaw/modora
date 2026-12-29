# SPDX-License-Identifier: Apache-2.0
"""Incoming email: routes (``deals@…`` → a model), replies matched to their thread, bounces.

An email reaches :meth:`MailRoute._receive` from the IMAP job (:meth:`MailRoute._cron_fetch`)
or from ``POST /mail/inbound`` (a raw MIME body signed with ``mail.inbound_secret``). In turn:

1. an email already received (same ``Message-ID``) is skipped;
2. a delivery report marks the original message ``failed`` and the address as bounced;
3. a reply is posted on its thread, found through ``In-Reply-To``/``References`` (the
   ``Message-ID`` of a message sent or received before) or through the signed reply-to address
   (``reply+<model>-<id>-<signature>@<mail.inbound_domain>``) outgoing emails carry;
4. an email to a route's address creates a record on the route's model (its subject as name,
   the route's defaults and owner) with the email as its first message and the sender as a
   follower;
5. anything else is dropped.

Parameters (``sys.config``): ``mail.inbound_domain`` (where replies arrive; without it
outgoing emails carry no reply-to address), ``mail.reply_alias`` (default ``reply``),
``mail.inbound_secret`` (the key signing ``POST /mail/inbound``), and for IMAP
``mail.imap_host``, ``mail.imap_port``, ``mail.imap_encryption`` (``ssl``, the default,
``starttls`` or ``none``), ``mail.imap_user``, ``mail.imap_password``, ``mail.imap_folder``
(default ``INBOX``).
"""

from __future__ import annotations

import contextlib
import email
import email.policy
import email.utils
import hashlib
import hmac
import imaplib
import logging
import secrets
import ssl
from collections.abc import Iterable
from email.message import EmailMessage, Message
from typing import Any

from modora import _, ui, view
from modora.db import check_outside
from modora.exceptions import ValidationError
from modora.orm import api, fields, models
from modora.orm.duplicates import records_by_key
from modora.tools.expr import ExpressionError, safe_eval

_logger = logging.getLogger(__name__)

TIMEOUT = 30
FETCH_BATCH = 50
"""Emails read from IMAP per run (the next run reads the rest)."""
FETCH_BYTES = 32 * 1024 * 1024
"""They are in memory until processed: a run stops reading once it has this much."""
BOUNCE_SENDERS = ("mailer-daemon", "postmaster")
RECIPIENT_HEADERS = ("To", "Cc", "Delivered-To", "X-Original-To", "Resent-To")


# ---------------------------------------------------------------- reply-to addresses
def _secret(env: Any) -> bytes:
    """The database's key for reply-to signatures (created on first use)."""
    config = env["sys.config"].sudo()
    value = config.get_param("mail.secret")
    if not value:
        value = secrets.token_hex(32)
        config.set_param("mail.secret", value)
    return value.encode()


def _signature(env: Any, model: str, res_id: int) -> str:
    message = f"{model}:{res_id}".encode()
    return hmac.new(_secret(env), message, hashlib.sha256).hexdigest()[:16]


def reply_address(env: Any, model: str, res_id: int) -> str | None:
    """The signed address replies about a record go to (``None`` without
    ``mail.inbound_domain``, or when the record's address would be too long)."""
    config = env["sys.config"].sudo()
    domain = (config.get_param("mail.inbound_domain") or "").strip().lstrip("@")
    if not domain:
        return None
    alias = (config.get_param("mail.reply_alias") or "reply").strip()
    local = f"{alias}+{model}-{res_id}-{_signature(env, model, res_id)}"
    return f"{local}@{domain}" if len(local) <= 64 else None


def _thread_of_address(env: Any, address: str) -> tuple[str, int] | None:
    """The ``(model, id)`` a signed reply-to address names, if its signature holds."""
    local = address.rsplit("@", 1)[0]
    _alias, plus, token = local.partition("+")
    if not plus:
        return None
    parts = token.rsplit("-", 2)
    if len(parts) != 3 or not parts[1].isdigit():
        return None
    model, res_id, signature = parts[0], int(parts[1]), parts[2]
    if not hmac.compare_digest(signature.lower(), _signature(env, model, res_id)):
        return None
    return model, res_id


# ---------------------------------------------------------------- reading emails
def _addresses(msg: Message, headers: Iterable[str]) -> list[str]:
    values = [str(value) for name in headers for value in msg.get_all(name, [])]
    return [addr.lower() for _name, addr in email.utils.getaddresses(values) if addr]


def _message_ids(value: str | None) -> list[str]:
    return [f"<{part.strip('<>')}>" for part in (value or "").split() if part.strip("<>")]


def _bounce_details(msg: Message) -> tuple[list[str], list[str], str]:
    """``(original Message-IDs, failed addresses, diagnostic)`` of a delivery report."""
    originals: list[str] = []
    failed: list[str] = []
    diagnostic = ""
    for part in msg.walk():
        kind = part.get_content_type()
        if kind == "message/delivery-status":
            for block in part.get_payload() or []:
                if not isinstance(block, Message):
                    continue
                recipient = str(
                    block.get("Final-Recipient") or block.get("Original-Recipient") or ""
                )
                if recipient:
                    failed.append(recipient.split(";")[-1].strip().strip("<>").lower())
                diagnostic = (
                    diagnostic or str(block.get("Diagnostic-Code") or "").split(";")[-1].strip()
                )
        elif kind in ("message/rfc822", "text/rfc822-headers", "message/rfc822-headers"):
            payload = part.get_payload()
            if isinstance(payload, list) and payload and isinstance(payload[0], Message):
                headers: Message = payload[0]
            else:
                text = payload if isinstance(payload, str) else ""
                headers = email.message_from_string(text, policy=email.policy.default)
            originals.extend(_message_ids(str(headers.get("Message-ID") or "")))
    if not originals:
        originals = _message_ids(str(msg.get("In-Reply-To") or "")) + _message_ids(
            str(msg.get("References") or "")
        )
    return list(dict.fromkeys(originals)), list(dict.fromkeys(failed)), diagnostic


def is_bounce(msg: Message) -> bool:
    """Whether ``msg`` is a delivery failure report."""
    if (
        msg.get_content_type() == "multipart/report"
        and str(msg.get_param("report-type", "")).lower() == "delivery-status"
    ):
        return True
    sender = email.utils.parseaddr(str(msg.get("From") or ""))[1].lower()
    return sender.split("@", 1)[0] in BOUNCE_SENDERS


class MailRoute(models.Model):
    _name = "mail.route"
    _description = "Email route"
    _order = "address, id"
    _rec_name = "address"

    name = fields.Char(translate=True, help="What the address is for.")
    active = fields.Boolean(default=True)
    address = fields.Char(required=True, help="The address emails arrive at: deals@example.com, "
                          "or only the part before @ to accept it on any domain.")  # fmt: skip
    model = fields.Char(required=True, help="Model of the records created, e.g. crm.deal.")
    defaults = fields.Text(help="Values of the new records, e.g. {'kind': 'support'}.")
    user_id = fields.Many2one("auth.user", string="Owner", ondelete="set null",
                              help="Creates the records, and is their user when the model has "
                              "a user_id field.")  # fmt: skip
    follow_sender = fields.Boolean(string="Sender follows", default=True,
                                   help="The sender follows the new record, so replies posted "
                                   "on it reach them.")  # fmt: skip

    _address_unique = models.UniqueIndex("address", message="Another route has this address.")

    @api.constrains("address", "model", "defaults")
    def _check_route(self) -> None:
        for route in self:
            if route.model not in self.env:
                raise ValidationError(
                    _(
                        "Route {address}: unknown model {model!r}.",
                        address=route.address,
                        model=route.model,
                    )
                )
            if "_message_receive" not in dir(type(self.env[route.model])):
                raise ValidationError(
                    _(
                        "Route {address}: {model} records have no messages (the model does not inherit mail.thread).",
                        address=route.address,
                        model=route.model,
                    )
                )
            try:
                route._defaults()
            except (ExpressionError, ValueError) as exc:
                raise ValidationError(
                    _("Route {address}: invalid defaults ({exc}).", address=route.address, exc=exc)
                ) from None

    def create(self, vals_list: list[dict[str, Any]]) -> Any:
        for values in vals_list:
            if values.get("address"):
                values["address"] = values["address"].strip().lower()
        return super().create(vals_list)

    def write(self, vals: dict[str, Any]) -> bool:
        if vals.get("address"):
            vals = {**vals, "address": vals["address"].strip().lower()}
        return super().write(vals)

    @api.private
    def _defaults(self) -> dict[str, Any]:
        self.ensure_one()
        if not self.defaults or not self.defaults.strip():
            return {}
        value = safe_eval(self.defaults, {})
        if not isinstance(value, dict):
            raise ValueError("defaults are a dictionary")
        return dict(value)

    @view(id="route_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("address"), ui.field("name"), ui.field("model"),
                       ui.field("user_id"), ui.field("active"))  # fmt: skip

    @view(id="route_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(ui.group(
            ui.group(ui.field("address"), ui.field("name"), ui.field("model"), name="main"),
            ui.group(ui.field("user_id"), ui.field("follow_sender"), ui.field("defaults"),
                     ui.field("active"), name="records"),
        )))  # fmt: skip

    # ------------------------------------------------------------ receiving
    @api.private
    def _receive(self, raw: bytes, source: str = "api") -> dict[str, Any]:
        """Process one raw email (see the module's docstring); returns what was done:
        ``{"action": "duplicate" | "bounce" | "reply" | "new" | "dropped", ...}``."""
        su = self.sudo()
        msg = email.message_from_bytes(raw, policy=email.policy.default)
        message_id = str(msg.get("Message-ID") or "").strip()
        if message_id and su.env["mail.message"].search_count(
            [("message_id", "=", message_id)], limit=1
        ):
            return {"action": "duplicate"}
        if is_bounce(msg):
            return su._bounce(msg)
        record = su._reply_thread(msg)
        if record:
            message = record._message_receive(msg)
            _logger.info(
                "email %s (%s): reply on %s,%s", message_id, source, record._name, record.id
            )
            return {"action": "reply", "model": record._name, "res_id": record.id,
                    "message_id": message.id}  # fmt: skip
        route = su._route_of(msg)
        if route:
            record = route._new_record(msg)
            message = record._message_receive(msg)
            _logger.info("email %s (%s): new %s,%s", message_id, source, record._name, record.id)
            return {"action": "new", "model": record._name, "res_id": record.id,
                    "message_id": message.id}  # fmt: skip
        _logger.info("email %s (%s): no thread or route, dropped", message_id, source)
        return {"action": "dropped"}

    @api.private
    def _reply_thread(self, msg: Message) -> Any:
        """The record an email replies to, or ``None``."""
        env = self.env
        ids = _message_ids(str(msg.get("In-Reply-To") or "")) + _message_ids(
            str(msg.get("References") or "")
        )
        if ids:
            known = env["mail.message"].search([("message_id", "in", ids)], order="id desc")
            for message in known:
                if message.res_model in env:
                    record = env[message.res_model].browse(message.res_id).exists()
                    if record:
                        return record
        for address in _addresses(msg, RECIPIENT_HEADERS):
            found = _thread_of_address(env, address)
            if found and found[0] in env:
                record = env[found[0]].browse(found[1]).exists()
                if record and "_message_receive" in dir(type(record)):
                    return record
        return None

    @api.private
    def _route_of(self, msg: Message) -> Any:
        """The route an email is addressed to, or ``None`` (an exact address wins)."""
        addresses = _addresses(msg, RECIPIENT_HEADERS)
        if not addresses:
            return None
        locals_ = [address.split("@", 1)[0] for address in addresses]
        routes = self.search([("address", "in", [*addresses, *locals_])])
        by_address = {route.address: route for route in routes}
        for address in addresses:
            if address in by_address:
                return by_address[address]
        for local in locals_:
            if local in by_address:
                return by_address[local]
        return None

    @api.private
    def _new_record(self, msg: Message) -> Any:
        """Create the record an email to this route opens (as the route's owner)."""
        self.ensure_one()
        model = self.env[self.model]
        if self.user_id:
            model = model.with_user(self.user_id).sudo()
        record = model._message_new(msg, self)
        if self.follow_sender:
            sender = sender_contact(self.env, msg, create=True)
            if sender:
                record.sudo().message_subscribe([sender.id])
        return record.sudo()

    @api.private
    def _bounce(self, msg: Message) -> dict[str, Any]:
        """Mark the bounced message failed and the failed addresses bounced."""
        originals, failed, diagnostic = _bounce_details(msg)
        env = self.env
        messages = env["mail.message"].search([("message_id", "in", originals)]) if originals else (
            env["mail.message"]
        )  # fmt: skip
        if not failed:
            failed = [a.lower() for m in messages for a in _plain_addresses(m._addresses())]
        reason = f"Bounced: {', '.join(failed) or 'unknown address'}"
        if diagnostic:
            reason += f" ({diagnostic})"
        if messages:
            messages.write({"email_state": "failed", "email_error": reason})
            messages._notify_sent()
        contacts = find_contacts(env, failed)
        if contacts:
            contacts.write({"email_bounced": fields.Datetime.now()})
        return {"action": "bounce", "messages": messages.ids, "addresses": failed}

    # ------------------------------------------------------------ IMAP
    @api.private
    def _fetch_needed(self) -> Any:
        host = self.env["sys.config"].sudo().get_param("mail.imap_host")
        return fields.Datetime.now() if host else None

    @api.private
    @api.needed("_fetch_needed")
    def _cron_fetch(self) -> int:
        """Read unseen emails from the IMAP mailbox (``mail.imap_*``) and process them; they
        are marked seen once that is committed. Returns how many were read."""
        config = self.env["sys.config"].sudo()
        settings = {key: config.get_param(key) for key in _IMAP_KEYS}
        if not settings["mail.imap_host"]:
            return 0
        cr = self.env.cr
        with cr.outside():
            emails = _imap_read(settings)
        for uid, raw in emails:
            try:
                with cr.savepoint():
                    self.sudo()._receive(raw, source="imap")
            except Exception:
                _logger.exception("could not process email %s from IMAP", uid)
        if emails:
            done = [uid for uid, _raw in emails]
            if cr.checkpoint():
                with cr.outside():
                    _imap_mark_seen(settings, done)
            else:
                cr.postcommit.add(lambda: _imap_mark_seen(settings, done))
        return len(emails)


class SysConfig(models.Model):
    _inherit = "sys.config"

    def create(self, vals_list: Any) -> Any:
        params = super().create(vals_list)
        params._wake_imap()
        return params

    def write(self, vals: Any) -> bool:
        result = super().write(vals)
        self._wake_imap()
        return result

    @api.private
    def _wake_imap(self) -> None:
        """A mailbox was named: its emails are fetched from now on."""
        if any(param.key == "mail.imap_host" and param.value for param in self.sudo()):
            self.env["sys.cron"]._wake("mail.route", "_cron_fetch")


_IMAP_KEYS = ("mail.imap_host", "mail.imap_port", "mail.imap_encryption", "mail.imap_user",
              "mail.imap_password", "mail.imap_folder")  # fmt: skip


def _imap_read(settings: dict[str, Any]) -> list[tuple[str, bytes]]:
    """The first unseen emails of the mailbox, as ``(uid, raw email)``."""
    check_outside("the IMAP server")
    client = _imap_connect(settings)
    try:
        client.select(settings.get("mail.imap_folder") or "INBOX")
        _typ, data = client.uid("search", None, "UNSEEN")  # type: ignore[arg-type]
        found = []
        size = 0
        for uid in [uid.decode() for uid in (data[0] or b"").split()][:FETCH_BATCH]:
            _typ, parts = client.uid("fetch", uid, "(RFC822)")
            raw = next((part[1] for part in parts if isinstance(part, tuple)), None)
            if raw is None:
                continue
            found.append((uid, bytes(raw)))
            size += len(raw)
            if size >= FETCH_BYTES:
                break
        return found
    finally:
        with contextlib.suppress(OSError, imaplib.IMAP4.error):
            client.logout()


def _imap_connect(settings: dict[str, Any]) -> imaplib.IMAP4:
    get = settings.get
    host = get("mail.imap_host") or ""
    encryption = (get("mail.imap_encryption") or "ssl").lower()
    port = int(get("mail.imap_port") or (993 if encryption == "ssl" else 143))
    if encryption == "ssl":
        client: imaplib.IMAP4 = imaplib.IMAP4_SSL(
            host, port, ssl_context=ssl.create_default_context(), timeout=TIMEOUT
        )
    else:
        client = imaplib.IMAP4(host, port, timeout=TIMEOUT)
        if encryption == "starttls":
            client.starttls(ssl.create_default_context())
    client.login(get("mail.imap_user") or "", get("mail.imap_password") or "")
    return client


def _imap_mark_seen(settings: dict[str, Any], uids: list[str]) -> None:
    try:
        client = _imap_connect(settings)
        try:
            client.select(settings.get("mail.imap_folder") or "INBOX")
            client.uid("store", ",".join(uids), "+FLAGS", "(\\Seen)")
        finally:
            client.logout()
    except (OSError, imaplib.IMAP4.error):
        _logger.exception("could not mark %d emails seen (they will be skipped as duplicates)",
                          len(uids))  # fmt: skip


def _plain_addresses(values: Iterable[str]) -> list[str]:
    return [addr for _name, addr in email.utils.getaddresses(list(values)) if addr]


def find_contacts(env: Any, addresses: Iterable[str]) -> Any:
    """The contacts with one of ``addresses`` (case-insensitive, one query)."""
    contacts = env["contact.contact"].sudo().with_context(active_test=False)
    found = records_by_key(contacts, "email", addresses)
    return contacts.browse(sorted({id_ for ids in found.values() for id_ in ids}))


def sender_contact(env: Any, msg: Message, create: bool = False) -> Any:
    """The contact of an email's sender (created when ``create`` and unknown)."""
    name, address = email.utils.parseaddr(str(msg.get("From") or ""))
    if not address:
        return env["contact.contact"].sudo().browse()
    found = find_contacts(env, [address])
    if found or not create:
        return found[:1]
    return env["contact.contact"].sudo().create({"name": name or address, "email": address})


def message_parts(msg: Message) -> tuple[str, list[tuple[str, bytes, str]]]:
    """The body of an email as HTML (its HTML part, else its text) and its attachments as
    ``(name, content, mimetype)``."""
    from modora.tools.html import text_to_html

    body = ""
    if isinstance(msg, EmailMessage):
        part = msg.get_body(("html", "plain"))
        if part is not None:
            content = part.get_content()
            body = content if part.get_content_type() == "text/html" else text_to_html(content)
        attachments: list[tuple[str, bytes, str]] = []
        for item in msg.iter_attachments():
            data = item.get_content()
            if isinstance(data, str):
                data = data.encode()
            elif isinstance(data, Message):
                data = data.as_bytes()
            attachments.append((item.get_filename() or "attachment", data, item.get_content_type()))
        return body, attachments
    payload = msg.get_payload(decode=True)
    return text_to_html(
        payload.decode("utf-8", "replace") if isinstance(payload, bytes) else ""
    ), []
