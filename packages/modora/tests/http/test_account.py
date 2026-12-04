# SPDX-License-Identifier: Apache-2.0
"""P11.5: account lifecycle over HTTP: throttling, invitation and reset links, two-factor
codes, passkeys, OpenID Connect sign-in and API key scopes."""

from __future__ import annotations

import base64
import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from modora.tests.webauthn import EcSigner, VirtualAuthenticator
from modora.tools import totp
from modora.tools.signatures import b64url_encode


@pytest.fixture(autouse=True)
def clean(env):
    """No throttling left over between tests (failures are committed)."""
    env["auth.throttle"].search([]).unlink()
    env.cr.commit()
    yield
    env.invalidate_all()
    env["auth.throttle"].search([]).unlink()
    env["auth.oidc_identity"].search([]).unlink()
    env.cr.commit()


@pytest.fixture
def user(env):
    """A user ``kim`` / ``kim-password``, removed after the test."""
    found = env["auth.user"].with_context(active_test=False).search([("login", "=", "kim")])
    found.unlink()
    created = env["auth.user"].create({
        "name": "Kim", "login": "kim", "email": "kim@example.com", "password": "kim-password",
        "group_ids": [("set", 0, [env.ref("base.group_user").id])],
    })  # fmt: skip
    env.cr.commit()
    yield created
    env.invalidate_all()
    created.exists().unlink()
    env.cr.commit()


def _post(client, url: str, **body: Any):
    return client.post(url, json=body)


def test_login_throttling(client, user):
    for _ in range(5):
        assert _post(client, "/web/session/login", login="kim", password="wrong").status_code == 401
    response = _post(client, "/web/session/login", login="kim", password="kim-password")
    assert response.status_code == 429
    assert int(response.headers["Retry-After"]) > 0
    assert "Too many attempts" in response.json()["error"]["message"]
    # another login from the same address still works
    assert _post(client, "/web/session/login", login="demo", password="demo").status_code == 200


def test_invitation_and_reset_links(client, env, user, login, rpc):
    login(client, "admin", "admin-secret")
    link = rpc(client, "auth.user", "invite_link", ids=[user.id])
    token = parse_qs(urlsplit(link).query)["token"][0]
    assert link.startswith("http://testserver/web/login?token=")
    info = _post(client, "/web/session/token", token=token).json()
    assert info == {"purpose": "invite", "login": "kim", "name": "Kim"}
    # base alone sends no email: inviting by email needs the mail module
    response = client.post("/rpc/auth.user/action_invite", json={"ids": [user.id]})
    assert "install the Mail module" in response.json()["error"]["message"]

    anonymous = client.__class__(client.app, headers={"X-Modora-Database": "one"})
    with anonymous:
        assert _post(anonymous, "/web/session/password", token=token,
                     password="chosen-1").json() == {"login": "kim"}  # fmt: skip
        again = _post(anonymous, "/web/session/password", token=token, password="chosen-2")
        assert again.status_code == 404  # single use
        assert _post(anonymous, "/web/session/login", login="kim",
                     password="chosen-1").status_code == 200  # fmt: skip

        # a reset request answers the same for known and unknown logins
        assert _post(anonymous, "/web/session/reset", login="kim").json() == {"sent": True}
        assert _post(anonymous, "/web/session/reset", login="nobody").json() == {"sent": True}
    env.invalidate_all()
    tokens = env["auth.token"].search([("user_id", "=", user.id)])
    assert tokens.mapped("purpose") == ["reset"]


def test_two_factor_codes(client, env, user, login, rpc):
    login(client, "kim", "kim-password")
    started = rpc(client, "auth.user", "totp_begin")
    assert started["uri"].startswith("otpauth://totp/")
    secret = started["secret"]
    response = client.post("/rpc/auth.user/totp_enable", json={"args": ["000000"]})
    assert response.json()["error"]["message"].startswith("That code is not right.")
    assert rpc(client, "auth.user", "totp_enable", args=[totp.code(secret, int(time.time()) // 30)])
    client.post("/web/session/logout", json={})

    first = _post(client, "/web/session/login", login="kim", password="kim-password").json()
    assert first["second_factor"] == "totp" and "uid" not in first
    wrong = _post(client, "/web/session/totp", ticket=first["ticket"], code="123456")
    assert wrong.status_code == 401
    code = totp.code(secret, int(time.time()) // 30)
    info = _post(client, "/web/session/totp", ticket=first["ticket"], code=code).json()
    assert info["login"] == "kim" and info["totp_enabled"] is True
    # the ticket is used up, and the same code does not work twice
    assert _post(client, "/web/session/totp", ticket=first["ticket"], code=code).status_code == 401
    second = _post(client, "/web/session/login", login="kim", password="kim-password").json()
    replay = _post(client, "/web/session/totp", ticket=second["ticket"], code=code)
    assert replay.status_code == 401

    client.headers["X-CSRF-Token"] = info["csrf_token"]
    assert rpc(client, "auth.user", "totp_disable", args=["kim-password"])
    env.invalidate_all()
    assert not user.totp_enabled


def test_passkeys(client, env, user, login):
    login(client, "kim", "kim-password")
    new = client.post("/web/session/passkey/new", json={}).json()
    options = new["options"]
    assert options["rp"]["id"] == "testserver"
    assert options["user"]["name"] == "kim"
    device = VirtualAuthenticator("testserver", "http://testserver")
    challenge = base64.urlsafe_b64decode(options["challenge"] + "==")
    credential = device.create(challenge, options["user"]["id"].encode())
    added = client.post("/web/session/passkey/register",
                        json={"ticket": new["ticket"], "name": "Laptop", "credential": credential})  # fmt: skip
    assert added.status_code == 200, added.text
    client.post("/web/session/logout", json={})
    client.cookies.clear()

    start = client.post("/web/session/passkey/challenge", json={}).json()
    response = device.get(base64.urlsafe_b64decode(start["options"]["challenge"] + "=="))
    signed_in = client.post("/web/session/passkey",
                            json={"ticket": start["ticket"], "credential": response})  # fmt: skip
    assert signed_in.status_code == 200, signed_in.text
    assert signed_in.json()["login"] == "kim"
    # the same answer to another challenge fails
    other = client.post("/web/session/passkey/challenge", json={}).json()
    replay = client.post("/web/session/passkey", json={"ticket": other["ticket"],
                                                       "credential": response})  # fmt: skip
    assert replay.status_code == 401
    env.invalidate_all()
    [passkey] = user.passkey_ids
    assert (passkey.name, passkey.sign_count) == ("Laptop", 1)


# ---------------------------------------------------------------- OpenID Connect
class Provider:
    """An OpenID Connect provider on 127.0.0.1 that signs ID tokens with an EC key."""

    def __init__(self) -> None:
        self.key = EcSigner()
        self.codes: dict[str, dict[str, Any]] = {}
        provider = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def reply(self, status: int, data: Any) -> None:
                body = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                if self.path == "/.well-known/openid-configuration":
                    self.reply(200, {
                        "issuer": provider.issuer,
                        "authorization_endpoint": f"{provider.issuer}/authorize",
                        "token_endpoint": f"{provider.issuer}/token",
                        "jwks_uri": f"{provider.issuer}/jwks",
                    })  # fmt: skip
                elif self.path == "/jwks":
                    self.reply(200, {"keys": [provider.key.jwk("k1")]})
                else:
                    self.reply(404, {})

            def do_POST(self) -> None:
                length = int(self.headers["Content-Length"])
                form = {k: v[0] for k, v in parse_qs(self.rfile.read(length).decode()).items()}
                grant = provider.codes.pop(form.get("code", ""), None)
                if grant is None or form.get("client_secret") != "shh":
                    self.reply(400, {"error": "invalid_grant"})
                    return
                digest = hashlib.sha256(form["code_verifier"].encode()).digest()
                if b64url_encode(digest) != grant["challenge"]:
                    self.reply(400, {"error": "invalid_grant", "error_description": "PKCE"})
                    return
                self.reply(200, {"access_token": "x", "token_type": "Bearer",
                                 "id_token": provider.id_token(grant)})  # fmt: skip

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.issuer = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def id_token(self, grant: dict[str, Any]) -> str:
        now = int(time.time())
        claims = {"iss": self.issuer, "aud": "modora-app", "iat": now, "exp": now + 300,
                  "nonce": grant["nonce"], **grant["claims"]}  # fmt: skip
        head = b64url_encode(json.dumps({"alg": "ES256", "kid": "k1"}).encode())
        body = b64url_encode(json.dumps(claims).encode())
        signature = self.key.sign(f"{head}.{body}".encode())
        return f"{head}.{body}.{b64url_encode(signature)}"

    def authorize(self, location: str, claims: dict[str, Any]) -> str:
        """What the provider does after the person signs in: a code for these claims."""
        query = {k: v[0] for k, v in parse_qs(urlsplit(location).query).items()}
        code = f"code-{len(self.codes)}-{time.time()}"
        self.codes[code] = {"nonce": query["nonce"], "challenge": query["code_challenge"],
                            "claims": claims}  # fmt: skip
        return f"/auth/oidc/callback?code={code}&state={query['state']}"


@pytest.fixture
def provider(env):
    found = Provider()
    record = env["auth.oidc_provider"].create({
        "name": "Example ID", "issuer": found.issuer, "client_id": "modora-app",
    })  # fmt: skip
    record.set_secret("shh")
    env.cr.commit()
    yield found, record
    found.server.shutdown()
    env.invalidate_all()
    record.exists().unlink()
    env.cr.commit()


def test_openid_connect(client, env, user, provider):
    fake, record = provider
    assert {"id": record.id, "name": "Example ID"} in client.get("/web/session/providers").json()
    start = client.get(f"/auth/oidc/{record.id}/start", follow_redirects=False)
    assert start.status_code == 303
    location = start.headers["location"]
    assert location.startswith(f"{fake.issuer}/authorize?")
    query = parse_qs(urlsplit(location).query)
    assert query["redirect_uri"] == ["http://testserver/auth/oidc/callback"]
    assert query["code_challenge_method"] == ["S256"]

    back = client.get(fake.authorize(location, {"sub": "p-1", "email": "KIM@example.com",
                                                "email_verified": True}),
                      follow_redirects=False)  # fmt: skip
    assert back.status_code == 303 and back.headers["location"] == "/web"
    assert client.get("/web/session/info").json()["login"] == "kim"
    env.invalidate_all()
    assert env["auth.oidc_identity"].search([("subject", "=", "p-1")]).user_id == user
    env.cr.commit()  # end the read: SQLite refuses a later write from an old snapshot

    # an unknown, unverified or replayed answer does not sign in
    fresh = client.__class__(client.app, headers={"X-Modora-Database": "one"})
    with fresh:
        location = fresh.get(f"/auth/oidc/{record.id}/start",
                             follow_redirects=False).headers["location"]  # fmt: skip
        callback = fake.authorize(location, {"sub": "p-2", "email": "stranger@example.com",
                                             "email_verified": True})  # fmt: skip
        refused = fresh.get(callback, follow_redirects=False)
        assert refused.headers["location"].startswith("/web/login?error=No+user+matches")
        again = fresh.get(callback, follow_redirects=False)  # the state was used up
        assert "expired" in again.headers["location"]
        assert fresh.get("/web/session/info").status_code == 401


# ---------------------------------------------------------------- API key scopes
def test_api_key_scopes(client, api_key):
    read_key = api_key("demo", scope="read")
    headers = {"Authorization": f"Bearer {read_key}"}
    found = client.post("/rpc/web.order/search_read", headers=headers,
                        json={"kwargs": {"fields": ["name"], "limit": 1}})  # fmt: skip
    assert found.status_code == 200
    for url, body in (("/rpc/web.order/create", {"args": [{"name": "X"}]}),
                      ("/rpc/web.order/action_done", {"ids": [1]})):  # fmt: skip
        refused = client.post(url, headers=headers, json=body)
        assert refused.status_code == 403, refused.text
        assert refused.json()["error"]["message"] == "This API key may only read."
    assert client.get("/api/v1/web.order", headers=headers).status_code == 200
    assert client.post("/api/v1/web.order", headers=headers,
                       json={"name": "X"}).status_code == 403  # fmt: skip
    assert client.post("/shop/nocsrf", headers=headers, json={}).status_code == 403

    scoped = api_key("demo", allowed_models="web.order, web.order.line")
    headers = {"Authorization": f"Bearer {scoped}"}
    assert client.post("/rpc/web.order/search_count", headers=headers,
                       json={"args": [[]]}).status_code == 200  # fmt: skip
    other = client.post("/rpc/auth.user/search_count", headers=headers, json={"args": [[]]})
    assert other.status_code == 403
    assert other.json()["error"]["message"] == "This API key may not use auth.user."
