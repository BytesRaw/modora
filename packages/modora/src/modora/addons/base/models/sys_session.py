# SPDX-License-Identifier: Apache-2.0
"""Login sessions and API keys.

Both identify a user by a random token sent with each request: the ``modora_session`` cookie
for browsers, ``Authorization: Bearer <key>`` for programs. Only a SHA-256 hash of each token
is stored (in a private field), so the table does not reveal usable credentials. Tokens carry
256 random bits, so a fast hash is enough; passwords use Argon2 (:mod:`modora.tools.passwords`).
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Any

from modora.exceptions import AccessError
from modora.orm import api, fields, models

SESSION_LIFETIME = timedelta(days=7)
"""How long a session lasts after its last use (sliding expiry)."""
TOUCH_INTERVAL = timedelta(hours=1)
"""How often a used session's expiry is pushed back (at most one write per interval)."""
API_KEY_PREFIX = "modora_"


def token_hash(token: str) -> str:
    """The stored form of a session token or API key."""
    return hashlib.sha256(token.encode()).hexdigest()


def csrf_token(token: str) -> str:
    """The CSRF token of a session: derived from the session token, so nothing extra is
    stored, and unknown to other sites, which cannot read the session cookie."""
    return hashlib.sha256(b"csrf:" + token.encode()).hexdigest()


class SysSession(models.Model):
    _name = "sys.session"
    _description = "Session"
    _order = "id desc"

    user_id = fields.Many2one("auth.user", required=True, ondelete="cascade", index=True)
    token_hash = fields.Char(private=True, required=True, copy=False)
    expires_at = fields.Datetime(required=True)
    last_seen = fields.Datetime()
    remote_addr = fields.Char(string="IP address")
    user_agent = fields.Char()
    context = fields.Json(help="Choices made during the session, e.g. allowed_company_ids.")

    _token_unique = models.UniqueIndex("token_hash")

    @api.private
    def _open(
        self, user_id: int, remote_addr: str | None = None, user_agent: str | None = None
    ) -> tuple[Any, str]:
        """Start a session for ``user_id``; returns ``(session, token)``."""
        token = secrets.token_urlsafe(32)
        now = fields.Datetime.now()
        session = self.sudo().create(
            {
                "user_id": user_id,
                "token_hash": token_hash(token),
                "expires_at": now + SESSION_LIFETIME,
                "last_seen": now,
                "remote_addr": remote_addr,
                "user_agent": (user_agent or "")[:250] or None,
            }
        )
        return session, token

    @api.private
    def _lookup(self, token: str) -> Any:
        """The live session of ``token`` (empty when unknown, expired or its user inactive)."""
        if not token or len(token) > 200:
            return self.browse()
        now = fields.Datetime.now()
        found = self.sudo().search_fetch(
            [("token_hash", "=", token_hash(token)), ("expires_at", ">", now)],
            ["user_id", "last_seen", "context"],
            limit=1,
        )
        if found and not found.user_id.active:
            return self.browse()
        return found

    @api.private
    def _touch(self, now: datetime | None = None) -> None:
        """Push the expiry back when the session was last touched a while ago."""
        now = now or fields.Datetime.now()
        stale = self.filtered(lambda s: not s.last_seen or now - s.last_seen >= TOUCH_INTERVAL)
        if stale:
            stale.sudo().write({"last_seen": now, "expires_at": now + SESSION_LIFETIME})

    @api.private
    def _revoke(self, user_ids: list[int], keep: list[int] | None = None) -> int:
        """End the sessions of ``user_ids`` (except the ``keep`` ones); returns how many."""
        domain: list[Any] = [("user_id", "in", user_ids)]
        if keep:
            domain.append(("id", "not in", keep))
        sessions = self.sudo().search(domain)
        sessions.unlink()
        return len(sessions)

    @api.private
    def _gc(self) -> int:
        """Delete expired sessions (meant to run as a scheduled job); returns how many."""
        expired = self.sudo().search([("expires_at", "<=", fields.Datetime.now())])
        expired.unlink()
        return len(expired)


def _default_user(model: Any) -> Any:
    return model.env.uid


class SysApiKey(models.Model):
    _name = "sys.api_key"
    _description = "API Key"
    _order = "id desc"

    name = fields.Char(required=True, help="What the key is used for.")
    user_id = fields.Many2one(
        "auth.user", required=True, ondelete="cascade", index=True, default=_default_user
    )
    prefix = fields.Char(readonly=True, help="The first characters of the key, to recognise it.")
    key_hash = fields.Char(private=True, required=True, copy=False)
    expires_at = fields.Datetime(help="The key stops working after this time (empty: never).")
    active = fields.Boolean(default=True)

    _key_unique = models.UniqueIndex("key_hash")

    @api.model
    def generate(self, name: str, expires_at: Any = None) -> str:
        """Create an API key for the current user and return it. The key is shown only now:
        the database keeps a hash of it."""
        self.check_access("create")
        return self._generate(self.env.uid, name, expires_at)

    @api.private
    def _generate(self, user_id: int, name: str, expires_at: Any = None) -> str:
        """Create an API key for ``user_id`` (no access check); returns the key."""
        key = API_KEY_PREFIX + secrets.token_urlsafe(32)
        self.sudo().create(
            {
                "name": name,
                "user_id": user_id,
                "prefix": key[: len(API_KEY_PREFIX) + 4],
                "key_hash": token_hash(key),
                "expires_at": expires_at,
            }
        )
        return key

    @api.private
    def _authenticate(self, key: str) -> int:
        """The id of the active user owning the live API key ``key``; raises otherwise."""
        if key and key.startswith(API_KEY_PREFIX) and len(key) < 200:
            now = fields.Datetime.now()
            found = self.sudo().search_fetch(
                [
                    ("key_hash", "=", token_hash(key)),
                    "|",
                    ("expires_at", "=", False),
                    ("expires_at", ">", now),
                ],
                ["user_id"],
                limit=1,
            )
            if found and found.user_id.active:
                return found.user_id.id
        raise AccessError("Invalid API key.")
