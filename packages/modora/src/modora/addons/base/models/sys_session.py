# SPDX-License-Identifier: Apache-2.0
"""Login sessions and API keys.

Both identify a user by a random token sent with each request: the ``modora_session`` cookie
for browsers, ``Authorization: Bearer <key>`` for programs. Only a SHA-256 hash of each token
is stored (in a private field), so the table does not reveal usable credentials. Tokens carry
256 random bits, so a fast hash is enough; passwords use Argon2 (:mod:`modora.tools.passwords`).

Every request authenticates, so what a token stands for (:class:`Credential`) is read in one
query and kept per process (:class:`CredentialCache`). The cache is only trusted while the
*session stamp* (row 3 of ``sys_registry_signal``, read with the registry sequence at the start
of each request) is unchanged: changing or deleting a session or an API key, and changing a
user's ``active``, ``lang``, ``tz`` or ``company_id`` or deleting a user, bump the stamp when
the transaction commits, so every process drops what it cached. Pushing a session's expiry
back (:meth:`SysSession._touch`) bumps nothing; that entry is simply read again.
"""

from __future__ import annotations

import hashlib
import secrets
import threading
from collections import OrderedDict
from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import sqlalchemy as sa

from modora import _
from modora.exceptions import AccessError, ConfirmIdentity
from modora.orm import api, fields, models

SESSION_LIFETIME = timedelta(days=7)
"""How long a session lasts after its last use (sliding expiry)."""
TOUCH_INTERVAL = timedelta(hours=1)
"""How often a used session's expiry is pushed back (at most one write per interval)."""
CONFIRM_LIFETIME = timedelta(minutes=10)
"""How long after signing in (or confirming it) a session may do what needs a fresh sign-in."""
API_KEY_PREFIX = "modora_"


def parse_models(value: str | None) -> frozenset[str] | None:
    """The model names of an API key's ``allowed_models`` (``None``: all models)."""
    names = frozenset(part.strip() for part in (value or "").replace("\n", ",").split(","))
    names -= {""}
    return names or None


def token_hash(token: str) -> str:
    """The stored form of a session token or API key."""
    return hashlib.sha256(token.encode()).hexdigest()


def csrf_token(token: str) -> str:
    """The CSRF token of a session: derived from the session token, so nothing extra is
    stored, and unknown to other sites, which cannot read the session cookie."""
    return hashlib.sha256(b"csrf:" + token.encode()).hexdigest()


# ---------------------------------------------------------------- credentials and their cache
_STAMP_ID = 3  # row of sys_registry_signal counting session, API key and user changes
_CACHE = "session.credentials"
_CACHE_SIZE = 10_000
_SIGNAL = sa.table(
    "sys_registry_signal", sa.column("id", sa.Integer), sa.column("sequence", sa.Integer)
)
_touching: ContextVar[bool] = ContextVar("modora_session_touch", default=False)


@dataclass(frozen=True, slots=True)
class Credential:
    """What a session token or an API key authenticates: the user, their language, timezone
    and company, and for a session its id, context and expiry."""

    uid: int
    lang: str
    tz: str
    session_id: int | None = None
    context: Mapping[str, Any] = field(default_factory=dict)
    expires_at: datetime | None = None
    last_seen: datetime | None = None
    company_id: int | None = None
    """The user's default company (``auth.user.company_id``)."""
    read_only: bool = False
    """An API key that may only read."""
    models: frozenset[str] | None = None
    """The models an API key may use through RPC and REST (``None``: all)."""

    def seed(self, env: Any) -> None:
        """Put the user's company into the transaction cache of ``env`` (``env.company`` then
        needs no query). The values are current: they change only with the session stamp,
        which this transaction read first."""
        user = env["auth.user"]
        company = user._fields["company_id"]
        env.transaction.cache[company].setdefault(
            self.uid, company.convert_from_column(self.company_id)
        )


class CredentialCache:
    """The credentials one process has verified, as of one session stamp (a bounded LRU)."""

    def __init__(self, stamp: int) -> None:
        self.stamp = stamp
        self._entries: OrderedDict[tuple[str, Any], Credential] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: tuple[str, Any]) -> Credential | None:
        with self._lock:
            found = self._entries.get(key)
            if found is not None:
                self._entries.move_to_end(key)
            return found

    def put(self, key: tuple[str, Any], value: Credential) -> None:
        with self._lock:
            self._entries[key] = value
            self._entries.move_to_end(key)
            while len(self._entries) > _CACHE_SIZE:
                self._entries.popitem(last=False)

    def discard(self, key: tuple[str, Any]) -> None:
        with self._lock:
            self._entries.pop(key, None)


def credential_cache(env: Any) -> CredentialCache | None:
    """The process's credential cache for the transaction of ``env`` (``None`` when it may not
    be used: no session stamp was read at the start of the transaction, or the transaction
    changed sessions, keys or users itself)."""
    from modora.addons.base.models.sys_access import _has_stamp

    signals = getattr(env.cr, "signals", None)
    if signals is None or env.cr.precommit.data.get(_CACHE) or not _has_stamp(env):
        return None
    stamp = signals.get(_STAMP_ID, 0)
    cache = env.registry.cache
    current = cache.get(_CACHE)
    if current is None or current.stamp < stamp:
        current = cache[_CACHE] = CredentialCache(stamp)
    return current if current.stamp == stamp else None  # an older snapshot: read the database


def credentials_changed(env: Any) -> None:
    """Sessions, API keys or what they carry changed: bump the session stamp at commit, so
    every process drops its cached credentials."""
    from modora.addons.base.models.sys_access import _has_stamp

    cr = env.cr
    if cr.precommit.data.get(_CACHE) or not _has_stamp(env):
        return
    cr.precommit.data[_CACHE] = True
    registry = env.registry

    def bump() -> None:
        stmt = (
            sa.update(_SIGNAL)
            .where(_SIGNAL.c.id == _STAMP_ID)
            .values(sequence=_SIGNAL.c.sequence + 1)
        )
        if cr.execute(stmt).rowcount == 0:
            cr.execute(sa.insert(_SIGNAL).values(id=_STAMP_ID, sequence=1))
        registry.cache.pop(_CACHE, None)

    cr.precommit.add(bump)


def _statements(env: Any) -> dict[str, sa.Select[Any]]:
    """The credential queries of the registry of ``env`` (built once, so compiled once)."""
    registry = env.registry
    found = registry.cache.get("session.statements")
    if found is not None:
        return found
    session = env["sys.session"]._sa_table
    key = env["sys.api_key"]._sa_table
    user = env["auth.user"]._sa_table
    now = sa.bindparam("now", type_=sa.DateTime())
    found = {
        "session": sa.select(
            session.c.id, session.c.user_id, session.c.context, session.c.last_seen,
            session.c.expires_at, user.c.lang, user.c.tz, user.c.company_id,
        )
        .join(user, user.c.id == session.c.user_id)
        .where(
            session.c.token_hash == sa.bindparam("hash"),
            session.c.expires_at > now,
            user.c.active == sa.true(),
        )
        .limit(1),
        "key": sa.select(
            key.c.user_id, key.c.expires_at, key.c.scope, key.c.allowed_models, user.c.lang,
            user.c.tz, user.c.company_id,
        )
        .join(user, user.c.id == key.c.user_id)
        .where(
            key.c.key_hash == sa.bindparam("hash"),
            key.c.active == sa.true(),
            sa.or_(key.c.expires_at.is_(None), key.c.expires_at > now),
            user.c.active == sa.true(),
        )
        .limit(1),
        "user": sa.select(user.c.lang, user.c.tz, user.c.company_id).where(
            user.c.id == sa.bindparam("uid")
        ),
    }  # fmt: skip
    registry.cache["session.statements"] = found
    return found


def user_credential(env: Any, uid: int) -> Credential:
    """The credential of user ``uid`` without session (the public user of anonymous visits)."""
    cache = credential_cache(env)
    found = cache.get(("user", uid)) if cache is not None else None
    if found is None:
        row = env.cr.execute(_statements(env)["user"], {"uid": uid}).first()
        found = Credential(
            uid,
            (row and row.lang) or "en_US",
            (row and row.tz) or "UTC",
            company_id=row.company_id if row else None,
        )
        if cache is not None:
            cache.put(("user", uid), found)
    return found


def require_confirmation(env: Any, message: str) -> None:
    """Let the user of ``env`` go on only in a browser session they signed in to, or confirmed,
    within :data:`CONFIRM_LIFETIME`; else raise :class:`ConfirmIdentity` with ``message`` (what
    they are about to do), on which the client asks for the password. Refused outright without
    a session of theirs: API keys, jobs, code acting for somebody else."""
    from modora.http import request

    session = request.session if request else None
    if session is None or session.uid != env.uid:
        raise AccessError(_("This is only possible for someone signed in to the web client."))
    record = env["sys.session"].sudo().browse(session.id)
    if (record.confirmed_at or datetime.min) < fields.Datetime.now() - CONFIRM_LIFETIME:
        raise ConfirmIdentity(message)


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
    confirmed_at = fields.Datetime(
        readonly=True, copy=False, help="When the user last proved who they are."
    )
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
        session._confirm()
        return session, token

    @api.private
    def _confirm(self) -> None:
        """The user of these sessions just proved who they are. Nothing else sets the time:
        :meth:`create` and :meth:`write` refuse it, whoever calls them."""
        self.flush_model()
        table = self._sa_table
        now = fields.Datetime.now()
        self.env.cr.execute(
            sa.update(table).where(table.c.id.in_(self.ids)).values(confirmed_at=now)
        )
        self.invalidate_recordset(["confirmed_at"])

    def create(self, vals_list: Any) -> Any:
        rows = [vals_list] if isinstance(vals_list, Mapping) else list(vals_list)
        if any("confirmed_at" in vals for vals in rows):
            raise AccessError(_("Sessions are confirmed by signing in."))
        return super().create(vals_list)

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
    def _credential(self, token: str | None) -> Credential | None:
        """What session ``token`` authenticates (``None`` when unknown, expired or its user
        inactive): from the process's cache, or one query. A session last touched a while ago
        is touched (:meth:`_touch`) and read again by the next request."""
        if not token or len(token) > 200:
            return None
        hashed = token_hash(token)
        now = fields.Datetime.now()
        cache = credential_cache(self.env)
        if cache is not None:
            found = cache.get(("session", hashed))
            if found is not None:
                assert found.expires_at is not None
                assert found.last_seen is not None
                if found.expires_at > now and now - found.last_seen < TOUCH_INTERVAL:
                    return found
                cache.discard(("session", hashed))
        row = self.env.cr.execute(_statements(self.env)["session"], {"hash": hashed, "now": now})
        row = row.first()
        if row is None:
            return None
        fields_ = self._fields
        found = Credential(
            row.user_id,
            row.lang or "en_US",
            row.tz or "UTC",
            row.id,
            fields_["context"].convert_from_column(row.context) or {},
            fields_["expires_at"].convert_from_column(row.expires_at),
            fields_["last_seen"].convert_from_column(row.last_seen),
            row.company_id,
        )
        if not found.last_seen or now - found.last_seen >= TOUCH_INTERVAL:
            self.browse(found.session_id)._touch(now)
        elif cache is not None:
            cache.put(("session", hashed), found)
        return found

    @api.private
    def _touch(self, now: datetime | None = None) -> None:
        """Push the expiry back when the session was last touched a while ago."""
        now = now or fields.Datetime.now()
        stale = self.filtered(lambda s: not s.last_seen or now - s.last_seen >= TOUCH_INTERVAL)
        if stale:
            token = _touching.set(True)  # a later expiry: cached credentials stay valid
            try:
                stale.sudo().write({"last_seen": now, "expires_at": now + SESSION_LIFETIME})
            finally:
                _touching.reset(token)

    def write(self, vals: Mapping[str, Any]) -> bool:  # type: ignore[override]
        if "confirmed_at" in vals:
            raise AccessError(_("Sessions are confirmed by signing in."))
        if not _touching.get():
            credentials_changed(self.env)
        return super().write(vals)

    def unlink(self) -> bool:
        credentials_changed(self.env)
        return super().unlink()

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
    scope = fields.Selection(
        [("full", "Full access"), ("read", "Read only")], default="full", required=True,
        help="Read only: the key may read records but not create, change or delete them.",
    )  # fmt: skip
    allowed_models = fields.Char(
        help="Models the key may use through RPC and the REST API, comma-separated "
        "(e.g. contact.contact, shop.order); empty: all.",
    )  # fmt: skip

    _key_unique = models.UniqueIndex("key_hash")

    @api.model
    def generate(
        self,
        name: str,
        expires_at: Any = None,
        scope: str = "full",
        allowed_models: str | None = None,
    ) -> str:
        """Create an API key for the current user and return it. The key is shown only now:
        the database keeps a hash of it. ``scope="read"`` makes a read-only key;
        ``allowed_models`` (comma-separated) limits the models it may use."""
        self.check_access("create")
        return self._generate(self.env.uid, name, expires_at, scope, allowed_models)

    @api.private
    def _generate(
        self,
        user_id: int,
        name: str,
        expires_at: Any = None,
        scope: str = "full",
        allowed_models: str | None = None,
    ) -> str:
        """Create an API key for ``user_id`` (no access check); returns the key."""
        key = API_KEY_PREFIX + secrets.token_urlsafe(32)
        from modora.addons.base.models.sys_audit import audit

        audit(self.env, {"event": "access", "model": "auth.user", "res_id": user_id,
                         "description": f"Created API key {name!r} ({scope})"})  # fmt: skip
        self.sudo().create(
            {
                "name": name,
                "user_id": user_id,
                "prefix": key[: len(API_KEY_PREFIX) + 4],
                "key_hash": token_hash(key),
                "expires_at": expires_at,
                "scope": scope,
                "allowed_models": allowed_models or False,
            }
        )
        return key

    def write(self, vals: Mapping[str, Any]) -> bool:  # type: ignore[override]
        credentials_changed(self.env)
        return super().write(vals)

    def unlink(self) -> bool:
        credentials_changed(self.env)
        from modora.addons.base.models.sys_audit import audit

        audit(self.env, *(
            {"event": "access", "model": "auth.user", "res_id": key.user_id.id,
             "description": f"Deleted API key {key.name!r} of {key.user_id.login}"}
            for key in self.sudo()
        ))  # fmt: skip
        return super().unlink()

    @api.private
    def _credential(self, key: str) -> Credential:
        """What the live API key ``key`` of an active user authenticates (from the process's
        cache, or one query); raises :class:`AccessError` otherwise."""
        if not key or not key.startswith(API_KEY_PREFIX) or len(key) >= 200:
            raise AccessError(_("Invalid API key."))
        hashed = token_hash(key)
        now = fields.Datetime.now()
        cache = credential_cache(self.env)
        found = cache.get(("key", hashed)) if cache is not None else None
        if found is not None and (found.expires_at is None or found.expires_at > now):
            return found
        row = self.env.cr.execute(_statements(self.env)["key"], {"hash": hashed, "now": now})
        row = row.first()
        if row is None:
            raise AccessError(_("Invalid API key."))
        expires = self._fields["expires_at"].convert_from_column(row.expires_at)
        found = Credential(
            row.user_id, row.lang or "en_US", row.tz or "UTC", expires_at=expires,
            company_id=row.company_id, read_only=row.scope == "read",
            models=parse_models(row.allowed_models),
        )  # fmt: skip
        if cache is not None:
            cache.put(("key", hashed), found)
        return found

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
        raise AccessError(_("Invalid API key."))
