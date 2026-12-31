# SPDX-License-Identifier: Apache-2.0
"""Account lifecycle: single-use tokens (invitations, password resets, sign-in steps), sign-in
throttling, two-factor codes (TOTP) and passkeys.

Tokens are random, kept only as SHA-256 hashes, expire, and are deleted when used. Throttling
counts failures per key (``login:<login>``, ``addr:<address>``, ``totp:<user>``,
``reset:<address>``) in the database, so every worker process sees them, and locks a key for a
growing time once it fails too often.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Iterable, Mapping
from datetime import timedelta
from typing import Any

from modora import _, _for, ui, view
from modora.addons.base.models.sys_audit import audit
from modora.addons.base.models.sys_session import token_hash
from modora.exceptions import AccessError, UserError, ValidationError
from modora.orm import api, fields, models
from modora.tools import totp

_logger = logging.getLogger(__name__)

PURPOSES = [
    ("invite", "Invitation"),
    ("reset", "Password reset"),
    ("login", "Second sign-in step"),
    ("passkey", "Passkey challenge"),
    ("oidc", "Single sign-on"),
]
LIFETIMES = {
    "invite": timedelta(days=7),
    "reset": timedelta(hours=1),
    "login": timedelta(minutes=5),
    "passkey": timedelta(minutes=5),
    "oidc": timedelta(minutes=10),
}
LIMITS: dict[str, tuple[int, timedelta]] = {
    "login": (5, timedelta(minutes=15)),
    "addr": (30, timedelta(minutes=15)),
    "totp": (5, timedelta(minutes=15)),
    "confirm": (5, timedelta(minutes=15)),
    "reset": (5, timedelta(hours=1)),
    "form": (20, timedelta(hours=1)),  # a public form, sent from one address
    "link": (30, timedelta(hours=1)),  # what is sent through a private link
}
"""Failures allowed per kind of key within a window before the key is locked."""
MAX_LOCK = timedelta(hours=1)


class Throttled(AccessError):
    """Too many failed attempts; ``retry_after`` seconds to wait."""

    def __init__(self, retry_after: int) -> None:
        super().__init__(
            _("Too many attempts. Try again in {count} seconds.", count=max(1, retry_after))
        )
        self.retry_after = max(1, retry_after)


class AuthToken(models.Model):
    _name = "auth.token"
    _description = "Account token"
    _order = "id desc"
    _log_access = False

    user_id = fields.Many2one("auth.user", string="User", ondelete="cascade", index=True)
    purpose = fields.Selection(PURPOSES, required=True)
    token_hash = fields.Char(private=True, required=True, copy=False)
    expires_at = fields.Datetime(required=True)
    data = fields.Json(private=True)

    _token_unique = models.UniqueIndex("token_hash")

    @api.private
    def _issue(
        self,
        purpose: str,
        user_id: int | None = None,
        data: Mapping[str, Any] | None = None,
        lifetime: timedelta | None = None,
    ) -> str:
        """A new token; an invitation or reset replaces the user's earlier ones."""
        su = self.sudo()
        if user_id and purpose in ("invite", "reset"):
            su.search([("user_id", "=", user_id), ("purpose", "=", purpose)]).unlink()
        token = secrets.token_urlsafe(32)
        su.create({
            "user_id": user_id or False, "purpose": purpose, "token_hash": token_hash(token),
            "expires_at": fields.Datetime.now() + (lifetime or LIFETIMES[purpose]),
            "data": dict(data or {}),
        })  # fmt: skip
        return token

    @api.private
    def _peek(self, token: str | None, purposes: Iterable[str]) -> Any:
        """The live token record of ``token`` for one of ``purposes`` (empty otherwise)."""
        if not token or not isinstance(token, str) or len(token) > 200:
            return self.sudo().browse()
        return self.sudo().search(
            [("token_hash", "=", token_hash(token)), ("purpose", "in", list(purposes)),
             ("expires_at", ">", fields.Datetime.now())], limit=1,
        )  # fmt: skip

    @api.private
    def _consume(self, token: str | None, purposes: Iterable[str]) -> tuple[Any, dict[str, Any]]:
        """Use ``token`` up: returns ``(user, data)``, ``data["purpose"]`` saying what it was
        for; raises :class:`AccessError` when it is unknown, expired or already used."""
        found = self._peek(token, purposes)
        if not found:
            raise AccessError(_("This link or step has expired or was already used."))
        user, data = found.user_id, dict(found.data or {})
        data["purpose"] = found.purpose
        found.unlink()
        return user, data

    @api.private
    def _gc(self) -> int:
        expired = self.sudo().search([("expires_at", "<=", fields.Datetime.now())])
        expired.unlink()
        return len(expired)


class AuthThrottle(models.Model):
    _name = "auth.throttle"
    _description = "Sign-in throttle"
    _log_access = False

    key = fields.Char(required=True)
    failures = fields.Integer(default=0)
    first_failure = fields.Datetime()
    locked_until = fields.Datetime()

    _key_unique = models.UniqueIndex("key")

    @api.private
    def _check(self, keys: Iterable[str]) -> None:
        """Raise :class:`Throttled` when one of ``keys`` is locked."""
        now = fields.Datetime.now()
        locked = self.sudo().search(
            [("key", "in", [k for k in keys if k]), ("locked_until", ">", now)]
        )
        if locked:
            wait = max((row.locked_until - now).total_seconds() for row in locked)
            raise Throttled(int(wait) + 1)

    @api.private
    def _fail(self, keys: Iterable[str]) -> None:
        """Count a failure for each key; lock the keys that failed too often."""
        su = self.sudo()
        now = fields.Datetime.now()
        wanted = [k for k in dict.fromkeys(keys) if k]
        rows = {row.key: row for row in su.search([("key", "in", wanted)])}
        new = []
        for key in wanted:
            limit, window = LIMITS[key.split(":", 1)[0]]
            row = rows.get(key)
            if row is None:
                new.append({"key": key, "failures": 1, "first_failure": now})
                continue
            failures = 1 if not row.first_failure or now - row.first_failure > window else (
                row.failures + 1
            )  # fmt: skip
            values: dict[str, Any] = {"failures": failures}
            if failures == 1:
                values["first_failure"] = now
            if failures >= limit:
                lock = min(timedelta(minutes=1) * 2 ** (failures - limit), MAX_LOCK)
                values["locked_until"] = now + lock
            row.write(values)
        if new:
            su.create(new)

    @api.private
    def _clear(self, keys: Iterable[str]) -> None:
        self.sudo().search([("key", "in", [k for k in keys if k])]).unlink()

    @api.private
    def _gc(self) -> int:
        old = fields.Datetime.now() - MAX_LOCK - timedelta(hours=1)
        stale = self.sudo().search([("first_failure", "<", old), "|",
                                    ("locked_until", "=", False), ("locked_until", "<", old)])  # fmt: skip
        stale.unlink()
        return len(stale)


def throttle_keys(login: str | None = None, addr: str | None = None) -> list[str]:
    keys = []
    if login:
        keys.append(f"login:{login.strip().lower()[:200]}")
    if addr:
        keys.append(f"addr:{addr}")
    return keys


class AuthUserAccount(models.Model):
    _inherit = "auth.user"

    totp_secret = fields.Char(private=True, copy=False)
    totp_pending = fields.Char(private=True, copy=False)
    totp_last_step = fields.Integer(private=True, copy=False)
    totp_enabled = fields.Boolean(string="Two-factor sign-in", compute="_compute_totp_enabled",
                                  store=True)  # fmt: skip
    passkey_ids = fields.One2many("auth.passkey", "user_id", string="Passkeys")

    @api.depends("totp_secret")
    def _compute_totp_enabled(self) -> None:
        for user in self:
            user.totp_enabled = bool(user.sudo().totp_secret)

    # ------------------------------------------------------------ invitations and resets
    @api.private
    def _base_url(self) -> str:
        """The address of the web client: ``web.base_url``, else the current request's."""
        base = self.env["sys.config"].sudo().get_param("web.base_url")
        if base:
            return base.rstrip("/")
        try:
            from modora.http import request

            return f"{request.scheme}://{request.headers.get('host') or request.host}"
        except (RuntimeError, LookupError, AttributeError):
            return ""

    @api.private
    def _token_link(self, purpose: str) -> str:
        """Issue a token for this user and return the web client's link to use it."""
        self.ensure_one()
        token = self.env["auth.token"]._issue(purpose, self.id)
        return f"{self._base_url()}/web/login?token={token}"

    @api.private
    def _account_email(self, subject: str, text: str) -> bool:
        """Email this user (the ``mail`` module sends it; without it nothing is sent and
        ``False`` is returned)."""
        _logger.warning("not emailing %s (%s): install the mail module", self.login, subject)
        return False

    def action_invite(self) -> bool:
        """Email each user a link to choose their password (valid for 7 days)."""
        self.check_access("write")
        missing = self.filtered(lambda u: not u.email)
        if missing:
            raise UserError(
                _("{mapped}: no email address to invite.", mapped=", ".join(missing.mapped("name")))
            )
        for user in self.sudo():
            link = user._token_link("invite")
            text = _for(
                user.lang,
                "Hello {name},\n\nYou are invited to sign in. Choose your password here (the "
                "link works for 7 days):\n\n{link}\n\nYour login: {login}\n",
                name=user.name, link=link, login=user.login,
            )  # fmt: skip
            if not user._account_email(_for(user.lang, "Your invitation"), text):
                raise UserError(_("Invitations are sent by email: install the Mail module."))
        return True

    def invite_link(self) -> str:
        """An invitation link for one user, to hand over another way (administrators)."""
        self.ensure_one()
        self.check_access("write")
        return self.sudo()._token_link("invite")

    @api.private
    def _request_reset(self, login: str) -> None:
        """Email a password reset link to the active user with this login or email address
        (nothing happens, silently, for unknown ones)."""
        value = (login or "").strip()
        if not value:
            return
        users = self.sudo().search(["|", ("login", "=", value), ("email", "=ilike", value)])
        for user in users.filtered(lambda u: u.email and u.active)[:1]:
            link = user._token_link("reset")
            user._account_email(
                _for(user.lang, "Reset your password"),
                _for(
                    user.lang,
                    "Hello {name},\n\nTo choose a new password, open this link (it works for one "
                    "hour):\n\n{link}\n\nIf you did not ask for it, ignore this email.\n",
                    name=user.name, link=link,
                ),
            )  # fmt: skip

    # ------------------------------------------------------------ two-factor codes
    @api.model
    def totp_begin(self) -> dict[str, str]:
        """Start enabling two-factor codes for the current user: the secret to add to an
        authenticator app (as text and as an ``otpauth://`` link)."""
        user = self.env.user.sudo()
        secret = totp.new_secret()
        user.write({"totp_pending": secret})
        issuer = self.env.company.name if self.env.company else "Modora"
        return {"secret": secret, "uri": totp.provisioning_uri(secret, user.login, issuer)}

    @api.model
    def totp_enable(self, code: str) -> bool:
        """Turn two-factor codes on with a first code from the app."""
        user = self.env.user.sudo()
        if not user.totp_pending or totp.verify(user.totp_pending, code) is None:
            raise ValidationError(_("That code is not right. Check the app and try again."))
        user.write({"totp_secret": user.totp_pending, "totp_pending": False,
                    "totp_last_step": 0})  # fmt: skip
        audit(self.env, {"event": "two_factor", "model": "auth.user", "res_id": user.id,
                         "description": f"Turned on two-factor sign-in for {user.login}"})  # fmt: skip
        return True

    @api.model
    def totp_disable(self, password: str) -> bool:
        """Turn two-factor codes off (asks for the password)."""
        user = self.env.user
        self._authenticate(user.login, password)
        user.sudo().write({"totp_secret": False, "totp_pending": False})
        audit(self.env, {"event": "two_factor", "model": "auth.user", "res_id": user.id,
                         "description": f"Turned off two-factor sign-in for {user.login}"})  # fmt: skip
        return True

    def action_totp_reset(self) -> bool:
        """Turn two-factor codes off for these users (administrators, for a lost phone)."""
        self.check_access("write")
        self.sudo().write({"totp_secret": False, "totp_pending": False})
        audit(self.env, *(
            {"event": "two_factor", "model": "auth.user", "res_id": user.id,
             "description": f"Turned off two-factor sign-in for {user.login}"}
            for user in self.sudo()
        ))  # fmt: skip
        return True

    @api.private
    def _totp_check(self, code: str) -> bool:
        """Whether ``code`` is the user's current code, used for the first time."""
        self.ensure_one()
        user = self.sudo()
        step = totp.verify(user.totp_secret or "", code) if user.totp_secret else None
        if step is None or step <= (user.totp_last_step or 0):
            return False
        user.write({"totp_last_step": step})
        return True


class AuthPasskey(models.Model):
    _name = "auth.passkey"
    _description = "Passkey"
    _order = "id"

    name = fields.Char(required=True, default="Passkey")
    user_id = fields.Many2one("auth.user", string="User", required=True, ondelete="cascade",
                              index=True)  # fmt: skip
    credential_id = fields.Char(required=True, readonly=True, copy=False)
    public_key = fields.Char(private=True, required=True, copy=False)
    sign_count = fields.Integer(readonly=True, copy=False)
    last_used = fields.Datetime(readonly=True, copy=False)

    _credential_unique = models.UniqueIndex("credential_id")

    def create(self, vals_list: Any) -> Any:
        passkeys = super().create(vals_list)
        audit(self.env, *(
            {"event": "two_factor", "model": "auth.user", "res_id": key.user_id.id,
             "description": f"Added passkey {key.name!r} for {key.user_id.login}"}
            for key in passkeys.sudo()
        ))  # fmt: skip
        return passkeys

    def unlink(self) -> bool:
        audit(self.env, *(
            {"event": "two_factor", "model": "auth.user", "res_id": key.user_id.id,
             "description": f"Removed passkey {key.name!r} of {key.user_id.login}"}
            for key in self.sudo()
        ))  # fmt: skip
        return super().unlink()

    @view(id="passkey_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("name"), ui.field("user_id"), ui.field("create_date"),
                       ui.field("last_used"), create=False)  # fmt: skip


def database_suffix() -> str:
    """``?db=`` when a visitor's browser would not be sent to this database by itself."""
    from urllib.parse import quote

    from modora.http import request

    try:
        if request.server.databases.default == request.db:
            return ""
        return f"?db={quote(request.db or '', safe='')}"
    except (RuntimeError, LookupError, AttributeError):
        return ""
