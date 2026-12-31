# SPDX-License-Identifier: Apache-2.0
"""Login, logout and session info for browser clients.

``POST /web/session/login`` with ``{"login": …, "password": …}`` sets the ``modora_session``
cookie (and ``modora_db``, so later requests go to the same database) and returns the session
info, including the ``csrf_token`` that cookie-authenticated requests send back in the
``X-CSRF-Token`` header. A user with two-factor codes gets ``{"second_factor": "totp",
"ticket": …}`` instead, and finishes with ``POST /web/session/totp``.

Failed attempts are counted per login and per address (``auth.throttle``): too many lock them
for a while (``429 Too Many Requests`` with ``Retry-After``). The account routes are in
:mod:`modora.addons.base.controllers.account`.
"""

from __future__ import annotations

from typing import Any

import msgspec

from modora import _, __version__
from modora.addons.base.models.auth_account import Throttled, throttle_keys
from modora.addons.base.models.sys_session import SESSION_LIFETIME, csrf_token
from modora.exceptions import AccessError
from modora.http import (
    BadRequest,
    Controller,
    Forbidden,
    TooManyRequests,
    Unauthorized,
    request,
    route,
)
from modora.http.request import DATABASE_COOKIE, SESSION_COOKIE, Session
from modora.orm import SUPERUSER_ID, Environment


class LoginPayload(msgspec.Struct):
    login: str
    password: str


def session_info() -> dict[str, Any]:
    """What the client needs to know about the user and the database."""
    env = request.env
    user = env.user
    companies = user.company_ids
    current = env.company
    return {
        "uid": user.id,
        "name": user.name,
        "login": user.login,
        "email": user.email or None,
        "theme": user.theme or "system",
        "glass": user.glass or "clear",
        "lang": env.context.get("lang"),
        "tz": env.context.get("tz"),
        "tz_known": bool(user.tz),  # else the client saves that of the browser
        "db": request.db,
        "is_admin": user.has_group("base.group_admin"),
        "company_id": current.id if current else None,
        "company_ids": env.companies.ids,
        "allowed_companies": _companies_info(companies),
        "csrf_token": request.csrf_token,
        "server_version": __version__,
        "registry_sequence": env.registry.sequence,
        "modules": list(env.registry.modules),
        "totp_enabled": bool(user.totp_enabled),
        **user.sudo()._session_values(),
    }


def _companies_info(companies: Any) -> list[dict[str, Any]]:
    """The companies the user may choose: which is a branch of which, and whether they have a
    logo (asked only when there is something to choose)."""
    logos = set()
    if len(companies) > 1:
        logos = set(companies.env["sys.attachment"].sudo().search([
            ("res_model", "=", companies._name), ("res_field", "=", "logo"),
            ("res_id", "in", companies.ids),
        ]).mapped("res_id"))  # fmt: skip
    return [
        {"id": c.id, "name": c.name, "parent_id": c.parent_id.id or None, "logo": c.id in logos}
        for c in companies
    ]


def root_env() -> Any:
    """A superuser environment on the request's transaction."""
    cr = request.cr
    assert cr is not None
    return Environment(cr, SUPERUSER_ID, {}, su=True)


def check_throttle(root: Any, keys: list[str]) -> None:
    try:
        root["auth.throttle"]._check(keys)
    except Throttled as exc:
        raise TooManyRequests(exc.message, headers={"Retry-After": str(exc.retry_after)}) from None


def record_failure(root: Any, keys: list[str], login: str = "", reason: str = "") -> None:
    """Count a failed attempt (and audit it) and commit it now: the request itself fails and
    rolls back."""
    root["auth.throttle"]._fail(keys)
    root["sys.audit"]._log("login_failed", reason or "Failed sign-in", user_id=None,
                           login=login[:200] or None)  # fmt: skip
    root.flush_all()
    root.cr.commit()


def open_session(root: Any, uid: int) -> dict[str, Any]:
    """Start a session for ``uid`` on this request (cookies set); returns the session info."""
    record, token = root["sys.session"]._open(
        uid, request.remote_addr, request.headers.get("user-agent")
    )
    request.session = Session(record.id, uid, token, csrf_token(token), {})
    user = root["auth.user"].browse(uid)
    root["sys.audit"]._log("login", f"{user.login} signed in", user_id=uid, login=user.login)
    request.update_env(
        user=uid,
        context={"lang": user.lang or "en_US", "tz": user.tz or "UTC", "session_id": record.id},
    )
    max_age = int(SESSION_LIFETIME.total_seconds())
    request.set_cookie(SESSION_COOKIE, token, max_age=max_age)
    if request.db:
        request.set_cookie(DATABASE_COOKIE, request.db, max_age=max_age)
    return session_info()


class SessionController(Controller):
    @route("/web/session/login", type="json", auth="public", methods=["POST"], csrf=False)
    def login(self) -> dict[str, Any]:
        try:
            payload = msgspec.json.decode(request.body or b"{}", type=LoginPayload)
        except msgspec.DecodeError as exc:
            raise BadRequest(_("invalid login request: {exc}", exc=exc)) from None
        root = root_env()
        keys = throttle_keys(payload.login, request.remote_addr)
        check_throttle(root, keys)
        try:
            uid = root["auth.user"]._authenticate(payload.login, payload.password)
        except AccessError as exc:
            record_failure(root, keys, payload.login, "Wrong login or password")
            raise Unauthorized(exc.message) from None
        root["auth.throttle"]._clear(keys[:1])
        if root["auth.user"].browse(uid).totp_enabled:
            ticket = root["auth.token"]._issue("login", uid)
            return {"second_factor": "totp", "ticket": ticket}
        return open_session(root, uid)

    @route("/web/session/totp", type="json", auth="public", methods=["POST"], csrf=False)
    def totp(self, ticket: str = "", code: str = "") -> dict[str, Any]:
        """The second sign-in step: a code from the user's authenticator app."""
        root = root_env()
        token = root["auth.token"]._peek(ticket, ["login"])
        if not token:
            raise Unauthorized("This sign-in has expired. Sign in again.")
        user = token.user_id
        keys = [f"totp:{user.id}", *throttle_keys(addr=request.remote_addr)]
        check_throttle(root, keys)
        if not user.active or not user._totp_check(str(code)):
            record_failure(root, keys, user.login, "Wrong two-factor code")
            raise Unauthorized("That code is not right.")
        token.unlink()
        root["auth.throttle"]._clear(keys[:1])
        return open_session(root, user.id)

    @route("/web/session/confirm", type="json", auth="user", methods=["POST"])
    def confirm(self, password: str = "", code: str = "") -> bool:
        """Prove again who is signed in, with the password (and the two-factor code of who
        has one), for what a :class:`~modora.exceptions.ConfirmIdentity` error asked it for."""
        session = request.session
        if session is None:
            raise BadRequest(_("Only browser sessions are confirmed."))
        root = root_env()
        user = root["auth.user"].browse(request.uid)
        keys = [f"confirm:{user.id}", *throttle_keys(user.login, request.remote_addr)]
        check_throttle(root, keys)
        try:
            right = root["auth.user"]._authenticate(user.login, str(password)) == user.id
        except AccessError:
            right = False
        if not right or (user.totp_enabled and not user._totp_check(str(code))):
            record_failure(root, keys, user.login, "Wrong password or code when confirming")
            raise Forbidden(_("That is not right. Try again."))
        root["auth.throttle"]._clear(keys[:2])
        root["sys.session"].browse(session.id)._confirm()
        return True

    @route("/web/session/logout", type="json", auth="user", methods=["POST"])
    def logout(self) -> bool:
        session = request.session
        if session is not None:
            request.env["sys.audit"]._log("logout", f"{request.env.user.login} signed out")
            request.env(su=True)["sys.session"].browse(session.id).unlink()
            request.delete_cookie(SESSION_COOKIE)
        return True

    @route("/web/session/info", type="json", auth="user", methods=["GET", "POST"])
    def info(self) -> dict[str, Any]:
        return session_info()

    @route("/web/session/companies", type="json", auth="user", methods=["POST"])
    def companies(self, company_ids: Any = None) -> dict[str, Any]:
        """Choose the companies the session works with (the first is the current one); the
        choice is kept with the session. Returns the session info."""
        if (
            not isinstance(company_ids, list)
            or not company_ids
            or not all(type(c) is int for c in company_ids)
        ):
            raise BadRequest(_("company_ids must be a non-empty list of company ids"))
        session = request.session
        if session is None:
            raise BadRequest(_("Only browser sessions choose companies."))
        root = root_env()
        allowed = set(root["auth.user"].browse(request.uid).company_ids.ids)
        if not set(company_ids) <= allowed:
            raise Forbidden(_("You are not allowed to access these companies."))
        chosen = list(dict.fromkeys(company_ids))
        record = root["sys.session"].browse(session.id)
        record.write({"context": {**(record.context or {}), "allowed_company_ids": chosen}})
        session.context["allowed_company_ids"] = chosen
        request.update_env(context={"allowed_company_ids": chosen})
        return session_info()
