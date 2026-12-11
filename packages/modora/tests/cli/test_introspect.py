# SPDX-License-Identifier: Apache-2.0
"""P12.9: `modora introspect`, the models of a database as JSON."""

import json


def test_introspect(cli, db_urls, addons_dir, tmp_path):
    url = db_urls("introspect")
    addons = ("--addons-path", str(addons_dir))
    cli("db", "init", "-d", url)
    cli("module", "install", "shop", "-d", url, *addons)

    whole = json.loads(cli("introspect", "-d", url, *addons).output)
    assert {"base", "shop"} <= set(whole["modules"])
    assert {"shop.order", "auth.user", "sys.view"} <= set(whole["models"])

    target = tmp_path / "shop.json"
    out = cli("introspect", "-d", url, *addons, "--addon", "shop", "--arch", "-o", str(target))
    assert "described" in out.output
    described = json.loads(target.read_text(encoding="utf-8"))["models"]
    assert "shop.order" in described and "auth.user" not in described
    order = described["shop.order"]
    assert order["kind"] == "model" and order["table"] == "shop_order"
    assert "shop" in order["modules"]
    creator = order["fields"]["create_uid"]
    assert creator["type"] == "many2one" and creator["relation"] == "auth.user"
    assert order["fields"]["state"] == {
        "type": "selection", "string": "State", "required": True, "module": "shop",
        "selection": [["draft", "Draft"], ["confirmed", "Confirmed"]]}  # fmt: skip
    public = {m["name"]: m for m in order["methods"]}
    assert "action_confirm" in public and public["action_confirm"]["public"]
    assert not any(name.startswith("_") for name in public)
    assert "write" not in public  # the ORM's own methods are left out
    assert order["views"] == []  # none stored: the client generates them

    users = json.loads(cli("introspect", "-d", url, "-m", "auth.user", "--arch").output)
    form = next(view for view in users["models"]["auth.user"]["views"] if view["type"] == "form")
    assert form["id"].startswith("base.") and form["arch"]["tag"] == "form"

    private = json.loads(cli("introspect", "-d", url, "-m", "auth.user", "--private").output)
    assert any(m["name"].startswith("_") for m in private["models"]["auth.user"]["methods"])
    unknown = cli("introspect", "-d", url, "-m", "no.such", ok=False)
    assert unknown.exit_code == 1 and "unknown models: no.such" in unknown.output
