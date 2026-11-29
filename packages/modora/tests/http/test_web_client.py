# SPDX-License-Identifier: Apache-2.0
"""P6.4/P6.7: the web addon's routes, menus and actions for the client, addon assets."""

from __future__ import annotations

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
