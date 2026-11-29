# SPDX-License-Identifier: Apache-2.0
"""Login, logout and session info for browser clients.

``POST /web/session/login`` with ``{"login": …, "password": …}`` sets the ``modora_session``
cookie (and ``modora_db``, so later requests go to the same database) and returns the session
info, including the ``csrf_token`` that cookie-authenticated requests send back in the
``X-CSRF-Token`` header.
"""

from __future__ import annotations

from typing import Any

import msgspec

from modora import __version__
from modora.addons.base.models.sys_session import SESSION_LIFETIME, csrf_token
from modora.exceptions import AccessError
from modora.http import BadRequest, Controller, Unauthorized, request, route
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
        "lang": env.context.get("lang"),
        "tz": env.context.get("tz"),
        "db": request.db,
        "is_admin": user.has_group("base.group_admin"),
        "company_id": current.id if current else None,
        "allowed_companies": [{"id": c.id, "name": c.name} for c in companies],
        "csrf_token": request.csrf_token,
        "server_version": __version__,
        "registry_sequence": env.registry.sequence,
        "modules": list(env.registry.modules),
    }


class SessionController(Controller):
    @route("/web/session/login", type="json", auth="public", methods=["POST"], csrf=False)
    def login(self) -> dict[str, Any]:
        try:
            payload = msgspec.json.decode(request.body or b"{}", type=LoginPayload)
        except msgspec.DecodeError as exc:
            raise BadRequest(f"invalid login request: {exc}") from None
        cr = request.cr
        assert cr is not None
        root = Environment(cr, SUPERUSER_ID, {}, su=True)
        try:
            uid = root["auth.user"]._authenticate(payload.login, payload.password)
        except AccessError as exc:
            raise Unauthorized(exc.message) from None
        record, token = root["sys.session"]._open(
            uid, request.remote_addr, request.headers.get("user-agent")
        )
        request.session = Session(record.id, uid, token, csrf_token(token), {})
        user = root["auth.user"].browse(uid)
        request.update_env(
            user=uid,
            context={"lang": user.lang or "en_US", "tz": user.tz or "UTC", "session_id": record.id},
        )
        max_age = int(SESSION_LIFETIME.total_seconds())
        request.set_cookie(SESSION_COOKIE, token, max_age=max_age)
        if request.db:
            request.set_cookie(DATABASE_COOKIE, request.db, max_age=max_age)
        return session_info()

    @route("/web/session/logout", type="json", auth="user", methods=["POST"])
    def logout(self) -> bool:
        session = request.session
        if session is not None:
            request.env(su=True)["sys.session"].browse(session.id).unlink()
            request.delete_cookie(SESSION_COOKIE)
        return True

    @route("/web/session/info", type="json", auth="user", methods=["GET", "POST"])
    def info(self) -> dict[str, Any]:
        return session_info()
