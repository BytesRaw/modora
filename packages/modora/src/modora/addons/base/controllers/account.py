# SPDX-License-Identifier: Apache-2.0
"""Account routes: password reset and invitation links, passkeys, OpenID Connect sign-in.

==========================================  =====================================================
``POST /web/session/reset``                 ``{login}``: email a reset link (always answers ok)
``POST /web/session/token``                 ``{token}``: what an invitation or reset link is for
``POST /web/session/password``              ``{token, password}``: choose the password (once)
``POST /web/session/passkey/challenge``     a challenge to sign in with a passkey
``POST /web/session/passkey``               ``{ticket, credential}``: sign in with a passkey
``POST /web/session/passkey/confirm``       (signed in) the same, to confirm the session
``POST /web/session/passkey/new``           (signed in) options to create a passkey
``POST /web/session/passkey/register``      (signed in) ``{ticket, name, credential}``: store it
``GET /web/session/providers``              the OpenID Connect providers, for the login page
``GET /auth/oidc/<id>/start``               go to a provider's sign-in page
``GET /auth/oidc/callback``                 come back from it, signed in
==========================================  =====================================================
"""

from __future__ import annotations

import secrets
from typing import Any
from urllib.parse import urlencode, urlsplit

from starlette.responses import RedirectResponse

from modora import _
from modora.addons.base.controllers.session import (
    check_throttle,
    open_session,
    record_failure,
    root_env,
)
from modora.addons.base.models.auth_account import throttle_keys
from modora.exceptions import AccessError, UserError
from modora.http import BadRequest, Controller, Forbidden, NotFound, Unauthorized, request, route
from modora.tools.signatures import b64url_decode, b64url_encode
from modora.tools.webauthn import WebAuthnError, verify_assertion, verify_registration

TIMEOUT_MS = 120_000


def relying_party(root: Any) -> tuple[str, str]:
    """``(rp id, origin)`` for passkeys: from ``web.base_url``, else the request."""
    base = root["sys.config"].get_param("web.base_url")
    if base:
        parts = urlsplit(base)
        return parts.hostname or "", f"{parts.scheme}://{parts.netloc}"
    host = request.headers.get("host") or request.host
    if request.server.config.proxy_mode and request.headers.get("x-forwarded-host"):
        host = request.headers["x-forwarded-host"].split(",")[0].strip()
    return request.host, f"{request.scheme}://{host}"


def _origin(root: Any) -> str:
    return relying_party(root)[1]


class Account(Controller):
    # ------------------------------------------------------------ invitations and resets
    @route("/web/session/reset", type="json", auth="public", methods=["POST"], csrf=False)
    def reset(self, login: str = "") -> dict[str, bool]:
        root = root_env()
        keys = [f"reset:{request.remote_addr}"]
        check_throttle(root, keys)
        root["auth.user"]._request_reset(str(login))
        root["auth.throttle"]._fail(keys)  # every request counts
        return {"sent": True}

    @route("/web/session/token", type="json", auth="public", methods=["POST"], csrf=False)
    def token(self, token: str = "") -> dict[str, Any]:
        found = root_env()["auth.token"]._peek(token, ["invite", "reset"])
        if not found:
            raise NotFound("This link has expired or was already used.")
        user = found.user_id
        return {"purpose": found.purpose, "login": user.login, "name": user.name}

    @route("/web/session/password", type="json", auth="public", methods=["POST"], csrf=False)
    def password(self, token: str = "", password: str = "") -> dict[str, Any]:
        if not isinstance(password, str) or not password:
            raise BadRequest(_("The password cannot be empty."))
        root = root_env()
        try:
            user, _data = root["auth.token"]._consume(token, ["invite", "reset"])
        except AccessError as exc:
            raise NotFound(exc.message) from None
        if not user.active:
            raise NotFound("This user is archived.")
        user._set_password(password)
        root["auth.throttle"]._clear(throttle_keys(user.login))
        return {"login": user.login}

    # ------------------------------------------------------------ passkeys
    @route("/web/session/passkey/challenge", type="json", auth="public", methods=["POST"],
           csrf=False)  # fmt: skip
    def passkey_challenge(self) -> dict[str, Any]:
        root = root_env()
        challenge = secrets.token_bytes(32)
        ticket = root["auth.token"]._issue("passkey", data={"challenge": b64url_encode(challenge)})
        rp_id, _origin = relying_party(root)
        return {"ticket": ticket, "options": {
            "challenge": b64url_encode(challenge), "rpId": rp_id, "timeout": TIMEOUT_MS,
            "userVerification": "preferred",
        }}  # fmt: skip

    def _passkey_user(self, root: Any, ticket: str, credential: Any) -> Any:
        """The user whose passkey answered the challenge of ``ticket``."""
        keys = throttle_keys(addr=request.remote_addr)
        check_throttle(root, keys)
        rp_id, origin = relying_party(root)
        try:
            user, data = root["auth.token"]._consume(ticket, ["passkey"])
            if user or not isinstance(credential, dict):
                raise WebAuthnError("not a sign-in challenge")
            passkey = root["auth.passkey"].search([("credential_id", "=", str(credential["id"]))])
            if not passkey or not passkey.user_id.active:
                raise WebAuthnError("unknown passkey")
            count = verify_assertion(
                credential["response"], cose_key=b64url_decode(passkey.public_key),
                stored_count=passkey.sign_count, challenge=b64url_decode(data["challenge"]),
                origin=origin, rp_id=rp_id,
            )  # fmt: skip
        except (AccessError, WebAuthnError, KeyError, TypeError, ValueError):
            record_failure(root, keys, reason="Passkey not accepted")
            raise Unauthorized("This passkey could not sign you in.") from None
        from modora.orm import fields

        passkey.write({"sign_count": count, "last_used": fields.Datetime.now()})
        return passkey.user_id

    @route("/web/session/passkey", type="json", auth="public", methods=["POST"], csrf=False)
    def passkey_login(self, ticket: str = "", credential: Any = None) -> dict[str, Any]:
        root = root_env()
        return open_session(root, self._passkey_user(root, ticket, credential).id)

    @route("/web/session/passkey/confirm", type="json", auth="user", methods=["POST"])
    def passkey_confirm(self, ticket: str = "", credential: Any = None) -> bool:
        """Prove again who is signed in (``/web/session/confirm``), with a passkey."""
        if request.session is None:
            raise BadRequest(_("Only browser sessions are confirmed."))
        root = root_env()
        if self._passkey_user(root, ticket, credential).id != request.uid:
            raise Forbidden(_("This passkey belongs to somebody else."))
        root["sys.session"].browse(request.session.id)._confirm()
        return True

    @route("/web/session/passkey/new", type="json", auth="user", methods=["POST"])
    def passkey_new(self) -> dict[str, Any]:
        """Options for ``navigator.credentials.create()`` for the current user."""
        root = root_env()
        user = root["auth.user"].browse(request.uid)
        challenge = secrets.token_bytes(32)
        ticket = root["auth.token"]._issue(
            "passkey", user.id, data={"challenge": b64url_encode(challenge)}
        )
        rp_id, _origin = relying_party(root)
        company = request.env.company
        return {"ticket": ticket, "options": {
            "challenge": b64url_encode(challenge),
            "rp": {"id": rp_id, "name": (company.name if company else "") or "Modora"},
            "user": {"id": b64url_encode(str(user.id).encode()), "name": user.login,
                     "displayName": user.name},
            "pubKeyCredParams": [{"type": "public-key", "alg": -7},
                                 {"type": "public-key", "alg": -257}],
            "authenticatorSelection": {"residentKey": "required", "requireResidentKey": True,
                                       "userVerification": "preferred"},
            "excludeCredentials": [{"type": "public-key", "id": key.credential_id}
                                   for key in user.passkey_ids],
            "timeout": TIMEOUT_MS, "attestation": "none",
        }}  # fmt: skip

    @route("/web/session/passkey/register", type="json", auth="user", methods=["POST"])
    def passkey_register(
        self, ticket: str = "", name: str = "", credential: Any = None
    ) -> dict[str, Any]:
        root = root_env()
        rp_id, origin = relying_party(root)
        try:
            user, data = root["auth.token"]._consume(ticket, ["passkey"])
        except AccessError as exc:
            raise BadRequest(exc.message) from None
        if user.id != request.uid:
            raise Forbidden(_("This challenge belongs to another user."))
        try:
            if not isinstance(credential, dict):
                raise WebAuthnError("no credential")
            found = verify_registration(
                credential["response"], challenge=b64url_decode(data["challenge"]),
                origin=origin, rp_id=rp_id,
            )  # fmt: skip
        except (WebAuthnError, KeyError, TypeError) as exc:
            raise BadRequest(_("The passkey could not be added: {exc}", exc=exc)) from None
        passkey = root["auth.passkey"].create({
            "name": (name or "Passkey")[:100], "user_id": user.id,
            "credential_id": found.credential_id,
            "public_key": b64url_encode(found.public_key), "sign_count": found.sign_count,
        })  # fmt: skip
        return {"id": passkey.id, "name": passkey.name}

    # ------------------------------------------------------------ OpenID Connect
    @route("/web/session/providers", type="json", auth="public", methods=["GET"])
    def providers(self) -> list[dict[str, Any]]:
        found = root_env()["auth.oidc_provider"].search([("active", "=", True)])
        return [{"id": provider.id, "name": provider.name} for provider in found]

    @route("/auth/oidc/{provider_id:int}/start", type="http", auth="public", methods=["GET"])
    def oidc_start(self, provider_id: int, redirect: str = "/web") -> RedirectResponse:
        root = root_env()
        provider = root["auth.oidc_provider"].browse(provider_id).exists()
        if not provider or not provider.active:
            raise NotFound("Unknown sign-in provider")
        after = redirect if redirect.startswith("/") and not redirect.startswith("//") else "/web"
        try:
            url = provider._authorization_url(f"{_origin(root)}/auth/oidc/callback", after)
        except UserError as exc:
            return _login_error(exc.message)
        return RedirectResponse(url, status_code=303)

    @route("/auth/oidc/callback", type="http", auth="public", methods=["GET"])
    def oidc_callback(
        self, code: str = "", state: str = "", error: str = "", error_description: str = ""
    ) -> RedirectResponse:
        if error:
            return _login_error(error_description or error)
        root = root_env()
        try:
            uid, after = root["auth.oidc_provider"]._callback(code, state)
        except (AccessError, UserError) as exc:
            return _login_error(exc.message)
        open_session(root, uid)
        safe = after if after.startswith("/") and not after.startswith("//") else "/web"
        return RedirectResponse(safe, status_code=303)


def _login_error(message: str) -> RedirectResponse:
    return RedirectResponse(f"/web/login?{urlencode({'error': message[:300]})}", status_code=303)
