# SPDX-License-Identifier: Apache-2.0
"""P5.2: passwords, sessions, CSRF and API keys."""

from contextlib import contextmanager
from datetime import timedelta

import pytest
from sqlalchemy import event
from sqlalchemy import text as sql_text
from starlette.testclient import TestClient

from modora.addons.base.models.sys_session import token_hash
from modora.exceptions import AccessError, ValidationError
from modora.orm import Command, fields
from modora.tools import passwords

from .conftest import ADMIN_PASSWORD


def test_password_hashing():
    hashed = passwords.hash_password("s3cret")
    assert hashed.startswith("$argon2id$")
    assert hashed != passwords.hash_password("s3cret")  # salted
    assert passwords.verify(hashed, "s3cret") == (True, None)
    assert passwords.verify(hashed, "wrong") == (False, None)
    assert passwords.verify(None, "s3cret") == (False, None)  # unknown user: same work
    assert passwords.verify("not a hash", "s3cret") == (False, None)
    with pytest.raises(ValueError, match="non-empty"):
        passwords.hash_password("")


def test_outdated_hashes_are_replaced():
    from argon2 import PasswordHasher

    weak = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash("pw")
    valid, new_hash = passwords.verify(weak, "pw")
    assert valid and new_hash and new_hash.startswith("$argon2id$")


def test_password_field_is_private(env):
    demo = env.ref("base.user_demo")
    assert demo.password_hash.startswith("$argon2id$")  # superuser code can read it
    as_admin = env["auth.user"].with_user(env.ref("base.user_admin"))
    assert "password_hash" not in as_admin.browse(demo.id).read()[0]
    with pytest.raises(AccessError, match="Password hash"):
        as_admin.browse(demo.id).read(["password_hash"])
    with pytest.raises(AccessError, match="Password hash"):  # no search oracle either
        as_admin.search([("password_hash", "like", "$argon2id$%")])
    with pytest.raises(AccessError, match="Password hash"):
        as_admin.browse(demo.id).write({"password_hash": "x"})
    copied = demo.copy({"login": "demo-copy"})
    assert not copied.password_hash


def test_password_hash_is_not_prefetched(env):
    """Reading a user (every request does) leaves the hash in the database."""
    assert env["auth.user"]._fields["password_hash"].prefetch is False
    env.invalidate_all()
    statements = []
    listener = lambda *args: statements.append(args[2])  # noqa: E731
    event.listen(env.cr.connection, "before_cursor_execute", listener)
    try:
        assert env.ref("base.user_demo").login == "demo"
    finally:
        event.remove(env.cr.connection, "before_cursor_execute", listener)
    reads = [s for s in statements if "FROM auth_user" in s]
    assert reads and not any("password_hash" in s for s in reads)


def test_authenticate(env):
    users = env["auth.user"]
    demo = env.ref("base.user_demo")
    assert users._authenticate("demo", "demo") == demo.id
    for login, password in (("demo", "nope"), ("nobody", "demo"), ("__system__", "")):
        with pytest.raises(AccessError, match="Wrong login or password"):
            users._authenticate(login, password)
    user = users.create({"name": "Pat", "login": "pat", "password": "pat-pw"})
    assert users._authenticate("pat", "pat-pw") == user.id
    user.active = False
    with pytest.raises(AccessError):
        users._authenticate("pat", "pat-pw")
    user.write({"active": True, "password": False})  # no password: no login
    with pytest.raises(AccessError):
        users._authenticate("pat", "pat-pw")


def test_login_logout_and_session_info(client, login, env):
    info = login(client, "admin", ADMIN_PASSWORD)
    admin = env.ref("base.user_admin")
    assert info["uid"] == admin.id
    assert info["is_admin"] is True
    assert info["theme"] == "system"
    assert info["glass"] == "clear"
    assert info["db"] == "one"
    main, *branches = info["allowed_companies"]
    assert main == {
        "id": env.ref("base.main_company").id, "name": "My Company", "parent_id": None,
        "logo": False,
    }  # fmt: skip
    parents = {branch["name"]: branch["parent_id"] for branch in branches}
    assert parents["North Branch"] == main["id"] and parents["Harbour Trading"] is None
    assert "webshop" in info["modules"]
    assert client.cookies.get("modora_db") == "one"
    session = env["sys.session"].search([("user_id", "=", admin.id)], limit=1)
    assert session.remote_addr == "testclient"
    assert client.get("/web/session/info").json()["csrf_token"] == info["csrf_token"]
    assert client.post("/web/session/logout").json() is True
    assert client.get("/web/session/info").status_code == 401
    env.cr.commit()  # see what the server committed
    assert not session.exists()


def test_wrong_password(client):
    response = client.post("/web/session/login", json={"login": "demo", "password": "x"})
    assert response.status_code == 401
    assert response.json()["error"]["message"] == "Wrong login or password."
    assert "modora_session" not in client.cookies
    bad = client.post("/web/session/login", json={"login": "demo"})
    assert bad.status_code == 400


def test_session_tokens_are_stored_hashed(client, login, env):
    login(client)
    token = client.cookies["modora_session"]
    stored = env["sys.session"].search([("token_hash", "=", token_hash(token))])
    assert stored.user_id == env.ref("base.user_demo")
    assert not env["sys.session"].search([("token_hash", "=", token)])


def test_csrf(client, login):
    info = login(client)
    del client.headers["X-CSRF-Token"]
    response = client.post("/shop/orders", json={})
    assert response.status_code == 403
    assert "CSRF" in response.json()["error"]["message"]
    client.headers["X-CSRF-Token"] = "0" * 64
    assert client.post("/shop/orders", json={}).status_code == 403
    client.headers["X-CSRF-Token"] = info["csrf_token"]
    assert client.post("/shop/orders", json={}).status_code == 200
    del client.headers["X-CSRF-Token"]
    assert client.post("/shop/nocsrf", json={}).json() == "ok"  # csrf=False
    assert client.get("/web/session/info").status_code == 200  # safe methods need no token


def test_expired_sessions(client, login, env):
    login(client)
    token = client.cookies["modora_session"]
    session = env["sys.session"].search([("token_hash", "=", token_hash(token))])
    session.expires_at = fields.Datetime.now() - timedelta(seconds=1)
    env.cr.commit()
    assert client.get("/web/session/info").status_code == 401
    assert env["sys.session"]._gc() >= 1
    assert not session.exists()


def test_sessions_slide_and_end_with_inactive_users(client, login, env):
    user = env["auth.user"].create(
        {"name": "Slider", "login": "slider", "password": "slide-pw",
         "group_ids": [Command.link(env.ref("base.group_user").id)]}
    )  # fmt: skip
    env.cr.commit()
    login(client, "slider", "slide-pw")
    session = env["sys.session"].search([("user_id", "=", user.id)])
    old = fields.Datetime.now() - timedelta(hours=2)
    session.write({"last_seen": old, "expires_at": old + timedelta(days=1)})
    env.cr.commit()
    assert client.get("/web/session/info").status_code == 200
    env.cr.commit()  # see what the server committed
    env.invalidate_all()
    assert session.last_seen > old  # touched: the expiry moved
    assert session.expires_at > fields.Datetime.now() + timedelta(days=6)
    user.active = False
    env.cr.commit()
    assert client.get("/web/session/info").status_code == 401


def test_change_password_ends_other_sessions(server, login, env, rpc):
    env["auth.user"].create(
        {"name": "Changer", "login": "changer", "password": "first-pw",
         "group_ids": [Command.link(env.ref("base.group_user").id)]}
    )  # fmt: skip
    env.cr.commit()
    headers = {"X-Modora-Database": "one"}
    with (
        TestClient(server.app(), headers=headers) as a,
        TestClient(server.app(), headers=headers) as b,
    ):
        login(a, "changer", "first-pw")
        login(b, "changer", "first-pw")
        wrong = a.post("/rpc/auth.user/change_password", json={"args": ["nope", "second-pw"]})
        assert wrong.status_code == 403
        assert rpc(a, "auth.user", "change_password", args=["first-pw", "second-pw"]) is True
        assert a.get("/web/session/info").status_code == 200  # the current session stays
        assert b.get("/web/session/info").status_code == 401  # the other one ended
    env.cr.commit()
    env.invalidate_all()
    assert env["auth.user"]._authenticate("changer", "second-pw")
    with pytest.raises(ValidationError):
        env["auth.user"].with_user(env.ref("base.user_demo")).change_password("demo", "")


def test_update_preferences(client, login, env, rpc):
    login(client, "demo", "demo")  # a plain user: may read users, not write them
    info = client.get("/web/session/info").json()
    assert (info["tz"], info["tz_known"]) == ("UTC", False)  # the client saves the browser's
    denied = client.post("/rpc/auth.user/write", json={
        "ids": [env.ref("base.user_demo").id], "args": [{"name": "Nope"}]})  # fmt: skip
    assert denied.status_code == 403
    values = {"name": "Demo User", "email": "demo@example.com", "theme": "dark", "tz": "Asia/Dubai",
              "glass": "tinted"}  # fmt: skip
    assert rpc(client, "auth.user", "update_preferences", args=[values]) is True
    info = client.get("/web/session/info").json()
    assert (info["name"], info["email"], info["theme"]) == ("Demo User", "demo@example.com", "dark")
    assert info["glass"] == "tinted"
    assert (info["tz"], info["tz_known"]) == ("Asia/Dubai", True)
    # other fields of the own record, and other users, stay out of reach
    refused = client.post(
        "/rpc/auth.user/update_preferences", json={"args": [{"login": "root", "name": "x"}]}
    )
    assert refused.status_code == 403
    assert "login" in refused.json()["error"]["message"]
    invalid = client.post("/rpc/auth.user/update_preferences", json={"args": [{"tz": "Mars/Base"}]})
    assert invalid.status_code == 422
    env.cr.commit()
    env.invalidate_all()
    demo = env.ref("base.user_demo")
    assert (demo.login, demo.theme, demo.tz) == ("demo", "dark", "Asia/Dubai")


def test_api_keys(client, api_key, env):
    key = api_key("demo")
    assert key.startswith("modora_")
    stored = env["sys.api_key"].search([("prefix", "=", key[:11])])
    assert stored.user_id == env.ref("base.user_demo")
    bearer = {"Authorization": f"Bearer {key}"}
    assert client.get("/shop/bearer", headers=bearer).json() == env.ref("base.user_demo").id
    # API keys need no CSRF token
    assert client.post("/shop/orders", json={}, headers=bearer).status_code == 200
    assert client.get("/shop/bearer").status_code == 401  # bearer routes need a key
    invalid = client.get("/shop/bearer", headers={"Authorization": "Bearer modora_wrong"})
    assert invalid.status_code == 401
    assert invalid.json()["error"]["message"] == "Invalid API key"
    stored.active = False
    env.cr.commit()
    assert client.get("/shop/bearer", headers=bearer).status_code == 401
    expired = api_key("demo", expires_at=fields.Datetime.now() - timedelta(minutes=1))
    assert (
        client.get("/shop/bearer", headers={"Authorization": f"Bearer {expired}"}).status_code
        == 401
    )


def test_users_generate_their_own_keys(client, login, rpc, env):
    login(client)
    key = rpc(client, "sys.api_key", "generate", args=["my script"])
    demo = env.ref("base.user_demo")
    with TestClient(client.app, headers={"X-Modora-Database": "one"}) as other:
        assert (
            other.get("/shop/bearer", headers={"Authorization": f"Bearer {key}"}).json() == demo.id
        )
    mine = rpc(client, "sys.api_key", "search_read", kwargs={"fields": ["name", "user_id"]})
    assert {row["user_id"] for row in mine} == {demo.id}  # only their own keys
    direct = client.post("/rpc/sys.api_key/create", json={"args": [{"name": "x", "key_hash": "y"}]})
    assert direct.status_code == 403  # the hash is set by the server only


# ---------------------------------------------------------------- credential cache (P9.7)
@contextmanager
def _statements(server, db="one"):
    """The SQL statements the server sends to database ``db`` during the block."""
    engine = server.registry(db).database.engine
    seen: list[str] = []
    listener = lambda *args: seen.append(args[2])  # noqa: E731
    event.listen(engine, "before_cursor_execute", listener)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", listener)


def _auth_reads(statements):
    return [s for s in statements if "sys_session" in s or "sys_api_key" in s or "auth_user" in s]


def test_sessions_are_authenticated_from_the_cache(server, client, login, env):
    login(client)
    with _statements(server) as first:
        assert client.get("/web/session/info").status_code == 200
    with _statements(server) as again:
        assert client.post("/rpc/web.order/search_count", json={"args": [[]]}).status_code == 200
        assert client.post("/rpc/web.order/search_count", json={"args": [[]]}).status_code == 200
    assert any("sys_session" in s for s in first)  # read once (one query with the user) ...
    assert not any("sys_session" in s for s in again)  # ... then known to this process
    assert len([s for s in first if "sys_session" in s]) == 1
    # a change made elsewhere (another process) bumps the session stamp: read again
    demo = env.ref("base.user_demo")
    demo.tz = "Asia/Dubai"
    env.cr.commit()
    with _statements(server) as after:
        assert client.get("/web/session/info").json()["tz"] == "Asia/Dubai"
    assert any("sys_session" in s for s in after)


def test_logout_ends_cached_sessions(server, login, env):
    headers = {"X-Modora-Database": "one"}
    with TestClient(server.app(), headers=headers) as client:
        login(client)
        token = client.cookies["modora_session"]
        assert client.get("/web/session/info").status_code == 200  # cached now
        assert client.post("/web/session/logout", json={}).status_code == 200
    with TestClient(server.app(), headers=headers, cookies={"modora_session": token}) as replay:
        assert replay.get("/web/session/info").status_code == 401


def test_session_changes_end_cached_sessions(server, client, login, env):
    login(client)
    assert client.get("/web/session/info").status_code == 200  # cached now
    token = client.cookies["modora_session"]
    env["sys.session"].search([("token_hash", "=", token_hash(token))]).unlink()
    env.cr.commit()
    assert client.get("/web/session/info").status_code == 401


def test_touching_a_session_keeps_the_cache(server, client, login, env):
    login(client)
    token = client.cookies["modora_session"]
    session = env["sys.session"].search([("token_hash", "=", token_hash(token))])
    old = fields.Datetime.now() - timedelta(hours=2)
    session.write({"last_seen": old})
    env.cr.commit()
    stamp_before = env.cr.execute(sql_text("SELECT id, sequence FROM sys_registry_signal")).all()
    assert client.get("/web/session/info").status_code == 200  # touched by the server
    env.cr.commit()
    stamp_after = env.cr.execute(sql_text("SELECT id, sequence FROM sys_registry_signal")).all()
    assert stamp_before == stamp_after  # a later expiry ends no cached session
    with _statements(server) as first:
        assert client.get("/web/session/info").status_code == 200
    with _statements(server) as second:
        assert client.get("/web/session/info").status_code == 200
    assert any("sys_session" in s for s in first)  # the touched session is read again once
    assert not any("sys_session" in s for s in second)


def test_api_keys_are_authenticated_from_the_cache(server, client, api_key, env):
    key = api_key("demo")
    bearer = {"Authorization": f"Bearer {key}"}
    demo = env.ref("base.user_demo").id
    assert client.get("/shop/bearer", headers=bearer).json() == demo
    with _statements(server) as again:
        assert client.get("/shop/bearer", headers=bearer).json() == demo
    assert not _auth_reads(again)
    env["sys.api_key"].search([("user_id", "=", demo)]).unlink()
    env.cr.commit()
    assert client.get("/shop/bearer", headers=bearer).status_code == 401


def test_deactivated_users_lose_cached_access(server, client, api_key, login, env):
    user = env["auth.user"].create(
        {"name": "Leaver", "login": "leaver", "password": "leave-pw",
         "group_ids": [Command.link(env.ref("base.group_user").id)]}
    )  # fmt: skip
    env.cr.commit()
    key = api_key("leaver")
    login(client, "leaver", "leave-pw")
    bearer = {"Authorization": f"Bearer {key}"}
    assert client.get("/web/session/info").status_code == 200
    assert client.get("/shop/bearer", headers=bearer).status_code == 200
    user.active = False
    env.cr.commit()
    assert client.get("/web/session/info").status_code == 401
    assert client.get("/shop/bearer", headers=bearer).status_code == 401


def test_company_changes_reach_cached_sessions(server, client, login, env):
    demo = env.ref("base.user_demo")
    other = env["org.company"].create({"name": "Second Co"})
    demo.write({"company_ids": [Command.link(other.id)]})
    env.cr.commit()
    login(client)
    first = client.get("/web/session/info").json()["company_id"]
    assert first == demo.company_id.id  # from the cached credential, without reading the user
    demo.company_id = other
    env.cr.commit()
    assert client.get("/web/session/info").json()["company_id"] == other.id


def test_company_switcher(client, login, env):
    """P11.6: a session chooses its companies; the choice holds for its later requests."""
    admin = env.ref("base.user_admin")
    main = env.ref("base.main_company")
    branch = env["org.company"].create({
        "name": "Pier 9", "parent_id": main.id, "logo": "aGVsbG8=",
    })  # fmt: skip
    admin.write({"company_ids": [("link", branch.id)]})
    env.cr.commit()
    try:
        info = login(client, "admin", ADMIN_PASSWORD)
        assert info["company_ids"] == [main.id]
        known = {c["id"]: c for c in info["allowed_companies"]}
        assert known[branch.id] == {"id": branch.id, "name": "Pier 9", "parent_id": main.id,
                                    "logo": True}  # fmt: skip
        assert (known[main.id]["parent_id"], known[main.id]["logo"]) == (None, False)
        response = client.post("/web/session/companies", json={"company_ids": [branch.id, main.id]})
        assert response.status_code == 200, response.text
        assert (response.json()["company_id"], response.json()["company_ids"]) == (
            branch.id, [branch.id, main.id]
        )  # fmt: skip
        info = client.get("/web/session/info").json()  # kept with the session
        assert (info["company_id"], info["company_ids"]) == (branch.id, [branch.id, main.id])
        other = env["org.company"].create({"name": "Not mine"})
        env.cr.commit()
        refused = client.post("/web/session/companies", json={"company_ids": [other.id]})
        assert refused.status_code == 403
        assert client.post("/web/session/companies", json={"company_ids": []}).status_code == 400
        # the user loses the branch: the session forgets the choice
        env.invalidate_all()
        admin.write({"company_ids": [("unlink", branch.id)]})
        env.cr.commit()
        info = client.get("/web/session/info").json()
        assert (info["company_id"], info["company_ids"]) == (main.id, [main.id])
    finally:
        env.invalidate_all()
        admin.write({"company_ids": [("unlink", branch.id)]})
        env.cr.commit()
