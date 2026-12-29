# SPDX-License-Identifier: Apache-2.0
"""Sign-in through OpenID Connect providers (authorization code flow with PKCE).

A provider is configured by its issuer address, client id and secret; its endpoints and keys
come from ``<issuer>/.well-known/openid-configuration``. A user signs in when the provider's
subject is linked to them (``auth.oidc_identity``), else, with ``link_by_email``, when the
provider vouches for an email address an active user has; with ``create_users`` an unknown
person gets a new user.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from modora import _, ui, view
from modora.db import check_outside
from modora.exceptions import AccessError, UserError
from modora.orm import api, fields, models
from modora.tools.signatures import SignatureError, jwt_decode

TIMEOUT = 10
CACHE_SECONDS = 3600


def _fetch_json(url: str, data: dict[str, str] | None = None) -> dict[str, Any]:
    """GET (or POST ``data`` as a form) and parse the JSON answer."""
    if not url.startswith(("https://", "http://")):
        raise UserError(_("Not a web address: {url}", url=url))
    check_outside("the sign-in provider")
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=body, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        detail = exc.read()[:300].decode("utf-8", "replace")
        raise UserError(
            _("The sign-in provider answered {code}: {detail}", code=exc.code, detail=detail)
        ) from None
    except (OSError, ValueError) as exc:
        raise UserError(_("The sign-in provider cannot be reached ({exc}).", exc=exc)) from None


class AuthOidcProvider(models.Model):
    _name = "auth.oidc_provider"
    _description = "Sign-in provider"
    _order = "sequence, id"

    name = fields.Char(required=True, help="Shown on the sign-in button.")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    issuer = fields.Char(required=True, help="e.g. https://accounts.example.com")
    client_id = fields.Char(string="Client id", required=True)
    client_secret = fields.Char(private=True)
    scope = fields.Char(default="openid email profile", required=True)
    link_by_email = fields.Boolean(
        string="Link by email", default=True,
        help="Sign in the user with the email address the provider confirms, the first time.",
    )  # fmt: skip
    create_users = fields.Boolean(help="Create a user for people the provider confirms and "
                                  "who have none.")  # fmt: skip

    def set_secret(self, secret: str) -> bool:
        """Store the client secret (it cannot be read back)."""
        self.check_access("write")
        self.sudo().write({"client_secret": secret or False})
        return True

    # ------------------------------------------------------------ provider metadata
    @api.private
    def _metadata(self) -> dict[str, Any]:
        """The provider's discovery document (cached per process for an hour)."""
        self.ensure_one()
        issuer = self.issuer.rstrip("/")
        cache = self.env.registry.cache
        key = f"oidc.metadata:{issuer}"
        found = cache.get(key)
        if found and found[0] > time.time():
            return found[1]
        with self.env.cr.outside():
            document = _fetch_json(f"{issuer}/.well-known/openid-configuration")
        if document.get("issuer", "").rstrip("/") != issuer:
            raise UserError(_("The provider's discovery document names another issuer."))
        cache[key] = (time.time() + CACHE_SECONDS, document)
        return document

    @api.private
    def _keys(self, refresh: bool = False) -> list[dict[str, Any]]:
        self.ensure_one()
        uri = self._metadata()["jwks_uri"]
        cache = self.env.registry.cache
        key = f"oidc.jwks:{uri}"
        found = cache.get(key)
        if found and found[0] > time.time() and not refresh:
            return found[1]
        with self.env.cr.outside():
            keys = _fetch_json(uri).get("keys") or []
        cache[key] = (time.time() + CACHE_SECONDS, keys)
        return keys

    # ------------------------------------------------------------ the flow
    @api.private
    def _authorization_url(self, redirect_uri: str, after: str = "/web") -> str:
        """Where to send the browser: the provider's sign-in page, with a state token (kept
        as a single-use ``auth.token``) carrying the nonce and the PKCE verifier."""
        self.ensure_one()
        verifier = secrets.token_urlsafe(48)
        nonce = secrets.token_urlsafe(16)
        state = self.env["auth.token"]._issue(
            "oidc", data={"provider": self.id, "nonce": nonce, "verifier": verifier,
                          "redirect_uri": redirect_uri, "after": after},
        )  # fmt: skip
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        query = urllib.parse.urlencode({
            "response_type": "code", "client_id": self.client_id, "redirect_uri": redirect_uri,
            "scope": self.scope, "state": state, "nonce": nonce,
            "code_challenge": challenge.decode().rstrip("="), "code_challenge_method": "S256",
        })  # fmt: skip
        endpoint = self._metadata()["authorization_endpoint"]
        return f"{endpoint}{'&' if '?' in endpoint else '?'}{query}"

    @api.model
    @api.private
    def _callback(self, code: str, state: str) -> tuple[int, str]:
        """Finish a sign-in: check the state, exchange the code, check the ID token and find
        (or link, or create) the user. Returns ``(user id, where to go next)``."""
        _user, data = self.env["auth.token"]._consume(state, ["oidc"])
        provider = self.sudo().browse(data.get("provider")).exists()
        if not provider or not provider.active:
            raise AccessError(_("This sign-in provider is not available."))
        endpoint = provider._metadata()["token_endpoint"]
        form = {
            "grant_type": "authorization_code", "code": code,
            "redirect_uri": data["redirect_uri"], "client_id": provider.client_id,
            "client_secret": provider.client_secret or "", "code_verifier": data["verifier"],
        }  # fmt: skip
        with self.env.cr.outside():
            tokens = _fetch_json(endpoint, form)
        id_token = tokens.get("id_token")
        if not isinstance(id_token, str):
            raise AccessError(_("The provider sent no ID token."))
        issuer = provider._metadata()["issuer"]
        try:
            try:
                claims = jwt_decode(id_token, provider._keys(), issuer=issuer,
                                    audience=provider.client_id)  # fmt: skip
            except SignatureError:  # the provider may have rotated its keys
                claims = jwt_decode(id_token, provider._keys(refresh=True), issuer=issuer,
                                    audience=provider.client_id)  # fmt: skip
        except SignatureError as exc:
            raise AccessError(_("The provider's ID token is not valid: {exc}.", exc=exc)) from None
        if claims.get("nonce") != data["nonce"]:
            raise AccessError(_("The provider's ID token answers another sign-in."))
        return provider._user_for(claims), data.get("after") or "/web"

    @api.private
    def _user_for(self, claims: dict[str, Any]) -> int:
        self.ensure_one()
        subject = str(claims.get("sub") or "")
        if not subject:
            raise AccessError(_("The provider's ID token names no subject."))
        identities = self.env["auth.oidc_identity"].sudo()
        users = self.env["auth.user"].sudo()
        found = identities.search([("provider_id", "=", self.id), ("subject", "=", subject)])
        if found:
            if not found.user_id.active:
                raise AccessError(_("This user is archived."))
            return found.user_id.id
        address = str(claims.get("email") or "").strip().lower()
        verified = claims.get("email_verified") in (True, "true")
        user = users.browse()
        if address and verified and self.link_by_email:
            candidates = users.search([("email", "=ilike", address)])
            user = candidates.filtered(lambda u: (u.email or "").lower() == address)[:1]
        if not user and address and verified and self.create_users:
            user = users.create({
                "name": claims.get("name") or address, "login": address, "email": address,
                "group_ids": [("set", 0, [self.env.ref("base.group_user").id])],
            })  # fmt: skip
        if not user:
            raise AccessError(
                _("No user matches this account. Ask an administrator to invite you.")
            )
        identities.create({"provider_id": self.id, "user_id": user.id, "subject": subject})
        return user.id

    @view(id="oidc_provider_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("sequence", widget="handle"), ui.field("name"),
                       ui.field("issuer"), ui.field("client_id"), ui.field("active"))  # fmt: skip

    @view(id="oidc_provider_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(ui.group(
            ui.group(ui.field("name"), ui.field("issuer"), ui.field("client_id"),
                     ui.field("scope"), name="provider"),
            ui.group(ui.field("link_by_email"), ui.field("create_users"), ui.field("active"),
                     name="users"),
        )))  # fmt: skip


class AuthOidcIdentity(models.Model):
    _name = "auth.oidc_identity"
    _description = "Sign-in provider account"
    _order = "id"

    provider_id = fields.Many2one("auth.oidc_provider", string="Provider", required=True,
                                  ondelete="cascade")  # fmt: skip
    user_id = fields.Many2one("auth.user", string="User", required=True, ondelete="cascade",
                              index=True)  # fmt: skip
    subject = fields.Char(required=True, help="The provider's id of the person.")

    _subject_unique = models.UniqueIndex("provider_id", "subject",
                                         message="This account is already linked.")  # fmt: skip
