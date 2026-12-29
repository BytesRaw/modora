# SPDX-License-Identifier: Apache-2.0
"""P6.4/P6.7: the web addon's routes, menus and actions for the client, addon assets."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from modora.addons.web.controllers import main as web


@pytest.fixture
def bundle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A stand-in for the built client (static/dist of the web addon)."""
    static = tmp_path / "web_static"
    (static / "dist" / "assets").mkdir(parents=True)
    (static / "dist" / "index.html").write_text("<!doctype html><div id=root></div>")
    (static / "dist" / "react.js").write_text("export default {};")
    (static / "dist" / "assets" / "index-abc123.js").write_text("console.log(1);")
    real = web.static_root
    monkeypatch.setattr(web, "static_root", lambda addon: static if addon == "web" else real(addon))
    return static


def test_client_page_and_files(server, client, bundle):
    assert client.get("/", follow_redirects=False).headers["location"] == "/web"
    page = client.get("/web")
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert page.headers["cache-control"] == "no-cache"
    assert "frame-ancestors 'self'" in page.headers["content-security-policy"]
    asset = client.get("/web/static/web/dist/assets/index-abc123.js")
    assert asset.headers["content-type"].startswith("text/javascript")
    assert "immutable" in asset.headers["cache-control"]
    assert client.get("/web/static/web/dist/react.js").headers["cache-control"] == "no-cache"
    # client addresses serve the page; reserved first segments do not
    for address in ("/web/contacts", "/web/contacts/42", "/web/action-3/new/contact-tags/7"):
        assert client.get(address).text == page.text, address
    assert client.get("/web/session/nothing").status_code == 404
    assert client.get("/web/new").status_code == 404
    # files of installed addons, never outside their static folder
    assert client.get("/web/static/webshop/dist/webshop.js").status_code == 200
    assert client.get("/web/static/webshop/src/notes.txt").status_code == 200
    assert client.get("/web/static/webshop/../__manifest__.py").status_code == 404
    assert client.get("/web/static/webshop/%2e%2e/__manifest__.py").status_code == 404
    assert client.get("/web/static/webshop_ext/dist/x.js").status_code == 404
    assert client.get("/web/static/nope/dist/x.js").status_code == 404
    # without a database (several, none chosen): the page and the web addon's files only
    with TestClient(server.app()) as anonymous:
        assert anonymous.get("/web").status_code == 200
        assert anonymous.get("/web/static/web/dist/react.js").status_code == 200
        assert anonymous.get("/web/static/webshop/dist/webshop.js").status_code == 404


def test_service_worker(server, client, bundle):
    """P21.5: the worker serves the client's pages only, and is asked for anew each time."""
    assert client.get("/web/sw.js").status_code == 404  # a client built without one
    (bundle / "dist" / "sw.js").write_text("const RESERVED = __RESERVED__;")
    worker = client.get("/web/sw.js")
    assert worker.headers["content-type"].startswith("text/javascript")
    assert worker.headers["service-worker-allowed"] == "/web"
    assert worker.headers["cache-control"] == "no-cache"
    reserved = json.loads(worker.text.removeprefix("const RESERVED = ").rstrip(";"))
    assert {"static", "content", "session", "export", "sw.js"} <= set(reserved)
    # every first segment under /web that has a route of its own is left to the server
    routes = server.routes(server.registry("one"))
    taken = {
        path.split("/")[2]
        for endpoint in routes.endpoints
        for path in endpoint.paths
        if path.startswith("/web/")
    }
    assert taken - {"{path:path}"} <= set(reserved)
    with TestClient(server.app()) as anonymous:  # without a database
        assert anonymous.get("/web/sw.js").status_code == 200


def test_precompressed_copies(server, client, bundle):
    """A file with ``.br``/``.gz`` copies is sent as the best copy the browser accepts."""
    assets = bundle / "dist" / "assets"
    source = "console.log('compressed');" * 50
    (assets / "app-1.js").write_text(source)
    (assets / "app-1.js.gz").write_bytes(gzip.compress(source.encode()))
    (assets / "app-1.js.br").write_bytes(b"brotli bytes")
    url = "/web/static/web/dist/assets/app-1.js"

    best = client.get(url, headers={"Accept-Encoding": "gzip, deflate, br, zstd"})
    assert best.headers["content-encoding"] == "br"
    assert best.headers["content-type"].startswith("text/javascript")
    assert best.headers["vary"] == "Accept-Encoding"
    assert "immutable" in best.headers["cache-control"]

    plain_http = client.get(url, headers={"Accept-Encoding": "gzip, deflate"})
    assert plain_http.headers["content-encoding"] == "gzip"
    assert plain_http.text == source  # the test client decodes gzip

    for header in ("identity", "br;q=0, gzip;q=0", ""):
        response = client.get(url, headers={"Accept-Encoding": header})
        assert "content-encoding" not in response.headers, header
        assert response.text == source
        assert response.headers["vary"] == "Accept-Encoding"

    # files without copies are sent as they are, with no Vary
    other = client.get(
        "/web/static/web/dist/assets/index-abc123.js", headers={"Accept-Encoding": "gzip"}
    )
    assert "content-encoding" not in other.headers and "vary" not in other.headers


def test_accepted_encodings():
    assert web.accepted_encodings("gzip, deflate, br;q=0.9") == {"gzip", "deflate", "br"}
    assert web.accepted_encodings("br;q=0, GZIP; q=1.0") == {"gzip"}
    assert web.accepted_encodings("gzip;q=nope") == set()
    assert web.accepted_encodings(None) == set()


def test_unbuilt_client(client, tmp_path, monkeypatch):
    monkeypatch.setattr(web, "static_root", lambda addon: tmp_path)
    page = client.get("/web")
    assert page.status_code == 503
    assert "modora web build" in page.text


def test_session_lists_addon_assets(client, login):
    info = login(client)
    assert info["assets"] == ["/web/static/webshop/dist/webshop.js"]
    assert client.get("/web/session/info").json()["assets"] == info["assets"]
    assert "web" in info["modules"]


def test_menus_and_actions(client, login, rpc, env):
    action = env["sys.action"].create(
        {"name": "Orders", "res_model": "web.order", "view_mode": "list,form",
         "context": {"search_defaults": ["draft"]}, "path": "web-orders"}
    )  # fmt: skip
    admins = env.ref("base.group_admin")
    root = env["sys.menu"].create({"name": "Shop", "sequence": 1})
    env["sys.menu"].create(
        [
            {"name": "Orders", "parent_id": root.id, "action_id": action.id},
            {"name": "Settings", "parent_id": root.id, "action_id": action.id,
             "group_ids": [admins.id]},
            {"name": "Empty", "parent_id": root.id},
        ]
    )  # fmt: skip
    env["sys.external_id"].create(
        {"module": "webshop", "name": "action_orders", "model": "sys.action", "res_id": action.id}
    )
    env.cr.commit()
    env.invalidate_all()
    try:
        login(client)  # demo: not an administrator
        menus = rpc(client, "sys.menu", "load_menus")
        shop = next(m for m in menus if m["name"] == "Shop")
        assert [m["name"] for m in shop["children"]] == ["Orders"]
        assert shop["children"][0]["action_id"] == action.id
        assert shop["children"][0]["action_path"] == "web-orders"
        loaded = rpc(client, "sys.action", "load_action", args=[action.id])
        assert (loaded["res_model"], loaded["view_mode"], loaded["context"]) == (
            "web.order", "list,form", {"search_defaults": ["draft"]},
        )  # fmt: skip
        assert loaded["path"] == "web-orders"
        # by external id, by path, by action-<id>
        for ref in ("webshop.action_orders", "web-orders", f"action-{action.id}", str(action.id)):
            assert rpc(client, "sys.action", "load_action", args=[ref]) == loaded, ref
        for ref in ("no-such-path", "action-999999"):
            assert (
                client.post("/rpc/sys.action/load_action", json={"args": [ref]}).status_code == 404
            )
        missing = client.post("/rpc/sys.action/load_action", json={"args": ["webshop.nope"]})
        assert missing.status_code == 404
        login(client, "admin", "admin-secret")
        shop = next(m for m in rpc(client, "sys.menu", "load_menus") if m["name"] == "Shop")
        assert [m["name"] for m in shop["children"]] == ["Orders", "Settings"]
    finally:
        root.unlink()
        action.unlink()
        env.cr.commit()


def test_translations_of_the_client(client):
    url = "/web/translations/ar_SA"
    answer = client.get(url, headers={"Accept-Encoding": "gzip"})  # nobody signed in
    assert answer.status_code == 200 and answer.headers["content-encoding"] == "gzip"
    said = answer.json()
    assert (said["lang"], said["direction"], said["terms"]["Save"]) == ("ar_SA", "rtl", "حفظ")
    assert len(said["terms"]["1 record"]) == 6  # the plural forms of Arabic
    again = client.get(url, headers={"If-None-Match": answer.headers["etag"]})
    assert again.status_code == 304 and not again.content
    plain = client.get(url, headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in plain.headers and plain.json() == said
    for lang in ("en_US", "xx_XX", "..%2F..%2Fweb", "ar%00"):
        assert client.get(f"/web/translations/{lang}").status_code == 404, lang
