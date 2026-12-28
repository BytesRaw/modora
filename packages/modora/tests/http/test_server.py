# SPDX-License-Identifier: Apache-2.0
"""P5.1 + P5.3: database selection, per-database routes, transactions and retries."""

import logging
import sqlite3

import pytest
from starlette.testclient import TestClient

from modora.config import Config
from modora.http import Server, StaticDatabases, create_app


def test_health_needs_no_database(server):
    with TestClient(server.app()) as client:  # no database header
        assert client.get("/web/health").json()["status"] == "ok"
        response = client.get("/shop/hello/x")
        assert response.status_code == 404
        assert "No database selected" in response.json()["error"]["message"]


def test_ready(server, databases, tmp_path):
    with TestClient(server.app()) as client:
        assert client.get("/web/ready").json() == {"status": "ok"}  # no database chosen
        assert client.get("/web/ready?db=two").json() == {"status": "ok"}
        assert client.get("/web/ready?db=nope").status_code == 503
    config = Config.load({"db_url": f"sqlite:///{(tmp_path / 'new.db').as_posix()}"}, environ={})
    (tmp_path / "new.db").touch()
    with TestClient(create_app(config)) as client:  # a database without a Modora schema
        response = client.get("/web/ready")
        assert response.status_code == 503
        assert "not initialized" in response.json()["error"]["message"]
        assert client.get("/web/health").status_code == 200
    down = "postgresql://nobody:x@127.0.0.1:1/gone?connect_timeout=2"
    with TestClient(create_app(Config.load({"db_url": down}, environ={}))) as client:
        response = client.get("/web/ready")
        assert response.status_code == 503
        assert response.json()["error"]["message"] == "The database cannot be reached"
        assert client.get("/web/health").status_code == 200


def test_database_selection(server, client, env):
    # anonymous visitors of public routes act as the public user
    public = env.ref("base.user_public")
    assert client.get("/shop/hello/ann").json() == {"text": "Hello ann", "uid": public.id}
    # the header, then ?db=, then the cookie choose the database
    assert "extended" not in client.get("/shop/hello/ann").json()
    two = {"X-Modora-Database": "two"}
    assert client.get("/shop/hello/ann", headers=two).json()["extended"] is True
    with TestClient(server.app()) as bare:
        assert bare.get("/shop/hello/ann?db=two").json()["extended"] is True
        bare.cookies.set("modora_db", "two")
        assert bare.get("/shop/hello/ann").json()["extended"] is True
        bare.cookies.set("modora_db", "gone")  # a stale cookie is ignored
        assert bare.get("/shop/hello/ann").status_code == 404
    unknown = client.get("/shop/hello/ann", headers={"X-Modora-Database": "nope"})
    assert unknown.status_code == 404
    assert unknown.json()["error"]["message"] == "Database 'nope' not found"


def test_routes_follow_installed_modules(client):
    assert client.get("/shop/added").status_code == 404  # webshop_ext is not installed in one
    assert client.get("/shop/added", headers={"X-Modora-Database": "two"}).json() == "added"


def test_dbfilter_and_default(databases, http_addons):
    catalogue = StaticDatabases({n: r.database for n, r in databases.items()}, default="one")
    config = Config.load({"dbfilter": "^%d$", "addons_path": [str(http_addons)]}, environ={})
    server = Server(config, databases=catalogue)
    with TestClient(server.app(), base_url="http://two.example.com") as client:
        assert client.get("/web/database/list").json() == ["two"]
        assert client.get("/shop/hello/a").json()["extended"] is True  # the only allowed one
        assert client.get("/shop/hello/a?db=one").status_code == 404  # filtered out
    with TestClient(server.app(), base_url="http://other.example.com") as client:
        assert client.get("/web/database/list").status_code == 404  # an unknown host
    config = Config.load({"addons_path": [str(http_addons)], "list_db": False}, environ={})
    server = Server(config, databases=catalogue)
    with TestClient(server.app()) as client:
        assert "extended" not in client.get("/shop/hello/a").json()  # the default database
        assert client.get("/web/database/list").status_code == 403
    server.registries.close()


def test_parameters_and_http_routes(client):
    assert client.get("/shop/hello/bo?greeting=Hi").json()["text"] == "Hi bo"
    page = client.get("/shop/page?x=7")
    assert page.headers["content-type"].startswith("text/html")
    assert page.text == "<p>7</p>"
    # other sites cannot frame a page, unless its handler has a policy of its own
    assert "frame-ancestors 'self'" in page.headers["content-security-policy"]
    data = client.get("/shop/hello/bo")
    assert "content-security-policy" not in data.headers
    assert data.headers["x-content-type-options"] == "nosniff"
    form = client.post("/shop/page", data={"x": "from form"})
    assert form.text == "<p>from form</p>"
    assert client.post("/shop/hello/bo").status_code == 405


def test_errors_roll_back(client, login, env):
    login(client)
    response = client.post("/shop/fail", json={"name": "never stored"})
    assert response.status_code == 400
    assert response.json()["error"] == {
        "type": "UserError", "message": "Rolled back", "status": 400
    }  # fmt: skip
    assert not env["web.order"].search([("name", "=", "never stored")])
    assert client.post("/shop/fail", json={}).status_code == 400  # missing parameter
    assert client.post("/shop/fail", json=[1]).status_code == 400  # not an object
    bad = client.post("/shop/fail", content=b"{", headers={"Content-Type": "application/json"})
    assert bad.status_code == 400
    text = client.post("/shop/fail", content=b"name=x", headers={"Content-Type": "text/plain"})
    assert text.status_code == 415  # JSON routes only take JSON (no cross-site form posts)


def test_unexpected_errors_are_hidden_and_logged(client, caplog):
    with caplog.at_level(logging.ERROR, logger="modora.http"):
        response = client.get("/shop/crash")
    assert response.status_code == 500
    assert response.json()["error"]["message"] == "Internal server error"
    assert "boom" not in response.text
    assert "RuntimeError: boom" in caplog.text


def test_serialization_failures_are_retried(client, login, env):
    login(client)
    response = client.post("/shop/retry", json={"key": "retry-a", "failures": 2})
    assert response.json() == 3
    # the failed attempts were rolled back: only the last attempt's order exists
    names = env["web.order"].search([("name", "like", "retry-a-")]).mapped("name")
    assert names == ["retry-a-3"]
    gave_up = client.post("/shop/retry", json={"key": "retry-b", "failures": 10})
    assert gave_up.status_code == 409
    assert not env["web.order"].search([("name", "like", "retry-b-")])


@pytest.mark.sqlite_only
def test_a_request_that_lost_to_a_writer_waits_for_its_turn(
    server, client, login, env, monkeypatch
):
    """Somebody else commits after each time the request has read: it must not lose every time."""
    order = env["web.order"].create({"name": "turn"})
    env.cr.commit()
    login(client)
    registry = server.registry("one")
    database, cls = registry.database.url.database, registry["web.order"]
    turns = []

    def write(self, vals):
        self.search_count([])
        other = sqlite3.connect(database, timeout=0, isolation_level=None)
        try:
            other.execute("UPDATE web_order SET amount = 1 WHERE id = ?", [order.id])
            turns.append("lost")
        except sqlite3.OperationalError:  # the request holds the lock: the other one waits
            turns.append("won")
        finally:
            other.close()
        return real(self, vals)

    real = cls.write
    monkeypatch.setattr(cls, "write", write)
    response = client.post(
        "/rpc/web.order/write", json={"ids": [order.id], "args": [{"name": "turn-2"}]}
    )
    assert response.status_code == 200, response.text
    assert turns == ["lost", "won"]


def test_request_size_limit(databases, http_addons, login):
    catalogue = StaticDatabases({"one": databases["one"].database})
    config = Config.load({"addons_path": [str(http_addons)], "max_request_size": 100}, environ={})
    server = Server(config, databases=catalogue)
    with TestClient(server.app()) as client:
        login(client)
        response = client.post("/shop/orders", json={"state": "draft", "pad": "x" * 200})
        assert response.status_code == 413
        assert client.post("/shop/orders", json={"state": "draft"}).status_code == 200
    server.registries.close()


def test_create_app_from_config(databases, http_addons, monkeypatch, tmp_path):
    db = databases["one"].database
    if db.dialect != "sqlite":
        pytest.skip("a configured URL names a real database")
    monkeypatch.chdir(tmp_path)
    url = db.url.render_as_string(hide_password=False)
    monkeypatch.setenv(
        "MODORA_SERVER_CONFIG",
        f'{{"db_url": "{url}", "addons_path": ["{http_addons.as_posix()}"]}}',
    )
    with TestClient(create_app()) as client:
        assert client.get("/shop/hello/z").json()["text"] == "Hello z"
        name = db.name
        assert client.get("/web/database/list").json() == [name]


def test_database_listing_is_refreshed_in_the_background(tmp_path, monkeypatch):
    """A listing older than its TTL is still served (no request waits on the server) and a
    background thread refreshes it; a new database shows up once that is done."""
    import time

    from modora.http import server as server_module
    from modora.http.server import ConfiguredDatabases

    (tmp_path / "alpha.db").touch()
    config = Config.load({"db_url": f"sqlite:///{(tmp_path / 'alpha.db').as_posix()}"}, environ={})
    catalogue = ConfiguredDatabases(config)
    assert catalogue.cached_names() is None  # nothing listed yet
    assert catalogue.names() == ["alpha"]
    (tmp_path / "beta.db").touch()
    assert catalogue.cached_names() == ["alpha"]  # still fresh
    monkeypatch.setattr(server_module, "_LIST_TTL", 0.0)
    assert catalogue.cached_names() == ["alpha"]  # stale: served while it refreshes
    deadline = time.monotonic() + 5
    while catalogue.cached_names() != ["alpha", "beta"] and time.monotonic() < deadline:
        time.sleep(0.01)
    assert catalogue.cached_names() == ["alpha", "beta"]


def test_requests_survive_lost_connections(server, client, login, db_kind):
    if db_kind != "pg":
        pytest.skip("PostgreSQL connections only")
    import sqlalchemy as sa

    login(client)
    assert client.get("/web/session/info").status_code == 200
    database = server.registry("one").database
    idle = list(database.engine.pool._pool.queue)  # type: ignore[attr-defined]
    pids = [record.dbapi_connection.info.backend_pid for record in idle]
    assert pids
    other = type(database)(str(database.url.render_as_string(hide_password=False)))
    try:
        with other.cursor() as cr:  # the server's pooled connections end, as on a restart
            for pid in pids:
                cr.execute(sa.text("SELECT pg_terminate_backend(:pid, 5000)"), {"pid": pid})
    finally:
        other.dispose()
    for _ in range(3):  # a request whose first statement finds a lost connection runs again
        assert client.get("/web/session/info").status_code == 200
