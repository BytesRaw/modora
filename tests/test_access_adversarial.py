# SPDX-License-Identifier: Apache-2.0
"""PLAN P12.1: a plain user tries to read, write and search outside their rights through RPC
and REST, on every model of the built-in addons and the ``shop`` app.

Ora (P12) acts with exactly these rights, so this suite is the security boundary of the
assistant too: every attack here must be refused, whoever asks.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest
from starlette.testclient import TestClient

from modora.config import Config
from modora.data import Command
from modora.http import Server, StaticDatabases
from modora.modules import Registries
from modora.orm import Environment, Registry

DB = "adversarial"
REFUSED = (403, 404)


@pytest.fixture(scope="module")
def registry(install_modules) -> Iterator[Registry]:
    with install_modules("shop", with_demo=True) as registry:
        with registry.environment() as env:
            _prepare(env)
        yield registry


def _prepare(env: Environment) -> None:
    """``clerk``: a shop user with records of their own; ``mallory``: a plain internal user
    (no shop rights), the attacker."""
    shop_user = env.ref("shop.group_shop_user")
    clerk = env["auth.user"].create({
        "name": "Clerk", "login": "clerk", "password": "clerk-secret",
        "email": "clerk@example.com", "group_ids": [Command.set([shop_user.id])],
    })  # fmt: skip
    env["auth.user"].create({
        "name": "Mallory", "login": "mallory", "password": "mallory-secret",
        "group_ids": [Command.set([env.ref("base.group_user").id])],
    })  # fmt: skip
    as_clerk = env(user=clerk.id, su=False)
    order = as_clerk["shop.order"].create(
        {"customer_id": env["contact.contact"].search([], limit=1).id}
    )
    as_clerk["sys.attachment"].create(
        {"name": "contract.txt", "res_model": "shop.order", "res_id": order.id, "content": b"x"}
    )
    order.activity_schedule(summary="Call back", user_id=clerk.id)
    order.message_post(body="Internal note", message_type="comment")
    as_clerk["sys.field_default"].set_default("shop.order", "note", "clerk default")
    as_clerk["sys.user_setting"].set_mine("columns:shop.order", {"hide": ["state"]})
    as_clerk["sys.saved_search"].create(
        {"name": "Mine", "model": "shop.order", "domain": "[]", "user_id": clerk.id}
    )
    env["sys.api_key"]._generate(clerk.id, "clerk key")
    env["mail.inbox"]._notify([{"user_id": clerk.id, "kind": "mention", "summary": "Psst"}])
    env["sys.webhook"].create({"name": "Hook", "url": "https://example.com/hook",
                               "model": "shop.order", "on_create": True})  # fmt: skip


@pytest.fixture(scope="module")
def server(registry) -> Iterator[Server]:
    registries = Registries(data_dir=registry.data_dir)
    yield Server(
        Config.load({}, environ={}),
        databases=StaticDatabases({DB: registry.database}),
        registries=registries,
    )
    registries.close()


@pytest.fixture(scope="module")
def demo(server) -> Iterator[TestClient]:
    with TestClient(server.app(), headers={"X-Modora-Database": DB}) as client:
        response = client.post(
            "/web/session/login", json={"login": "mallory", "password": "mallory-secret"}
        )
        assert response.status_code == 200, response.text
        client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
        with TestClient(server.app(), headers={"X-Modora-Database": DB}) as other:
            login = {"login": "clerk", "password": "clerk-secret"}  # clerk has a session too
            assert other.post("/web/session/login", json=login).status_code == 200
        yield client


@pytest.fixture
def env(registry) -> Iterator[Environment]:
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {}, su=True)
    finally:
        cr.close()


def _call(client: TestClient, model: str, method: str, **body: Any) -> Any:
    return client.post(f"/rpc/{model}/{method}", json=body)


def _demo_env(env: Environment) -> Environment:
    return env(user=env["auth.user"].search([("login", "=", "mallory")]).id, su=False)


def _concrete(env: Environment) -> list[str]:
    return sorted(name for name, cls in env.registry.models.items() if not cls._abstract)


def _denied(env: Environment, operation: str) -> list[str]:
    demo = _demo_env(env)
    return [name for name in _concrete(env) if not demo[name]._access_info(operation)[0]]


def _one_id(env: Environment, model: str) -> int:
    record = env[model].with_context(active_test=False).search([], limit=1)
    if not record:  # transient and empty models: any id will do, access comes first
        return 1
    return record.id


def _ok(response: Any) -> Any:
    assert response.status_code == 200, response.text
    return response.json()


def _refused(response: Any) -> None:
    assert response.status_code in REFUSED, (response.status_code, response.text)


# ---------------------------------------------------------------- model permissions
def test_unreadable_models_refuse_every_read(demo, env):
    denied = _denied(env, "read")
    assert {"sys.config", "sys.access", "sys.audit", "sys.cron", "sys.webhook",
            "sys.automation_rule", "sys.settings", "shop.order", "auth.oidc_provider",
            "sys.module"} <= set(denied)  # fmt: skip
    for model in denied:
        record_id = _one_id(env, model)
        attempts = [
            ("search", {"args": [[]]}),
            ("search_read", {"kwargs": {"domain": [], "fields": ["id"]}}),
            ("search_count", {"args": [[]]}),
            ("search_fetch", {"args": [[], ["id"]]}),
            ("read_group", {"args": [[], []]}),
            ("read_group_spec", {"args": [[], []]}),
            ("search_read_spec", {"kwargs": {"spec": {"id": {}}}}),
            ("read_board", {"args": [{"id": {}}, [], ["id"]]}),
            ("name_search", {"args": [""]}),
            ("read", {"ids": [record_id], "args": [["id"]]}),
            ("read_spec", {"ids": [record_id], "args": [{"id": {}}]}),
            ("copy_data", {"ids": [record_id]}),
            ("export_data", {"ids": [record_id], "args": [["id"]]}),
            ("find_duplicates", {"ids": [record_id]}),
            ("exists", {"ids": [record_id]}),
        ]
        for method, body in attempts:
            response = _call(demo, model, method, **body)
            assert response.status_code in REFUSED, (model, method, response.text)
        _refused(demo.get(f"/api/v1/{model}"))
        _refused(demo.get(f"/api/v1/{model}/{record_id}"))


def test_unwritable_models_refuse_every_change(demo, env):
    for model in _denied(env, "create"):
        _refused(_call(demo, model, "create", args=[{}]))
        if model == "mail.inbox":  # its load() reads the inbox
            continue
        loaded = _ok(_call(demo, model, "load", args=[["id"], [["x.y"]]]))
        assert loaded["ids"] == [] and "not allowed" in loaded["messages"][0]["message"], model
        _refused(demo.post(f"/api/v1/{model}", json={}))
    for model in _denied(env, "write"):
        record_id = _one_id(env, model)
        _refused(_call(demo, model, "write", ids=[record_id], args=[{}]))
        _refused(_call(demo, model, "save", ids=[record_id], args=[{}]))
        _refused(demo.patch(f"/api/v1/{model}/{record_id}", json={}))
    for model in _denied(env, "unlink"):
        record_id = _one_id(env, model)
        _refused(_call(demo, model, "unlink", ids=[record_id]))
        _refused(demo.delete(f"/api/v1/{model}/{record_id}"))
    for model in _denied(env, "create"):
        record_id = _one_id(env, model)
        _refused(_call(demo, model, "copy", ids=[record_id]))


def test_settings_and_technical_models_are_admin_only(env):
    """Besides a short reviewed list, no internal user changes ``sys.*`` models, and nobody
    but administrators reads settings and technical configuration."""
    demo = _demo_env(env)
    own_records = {"sys.attachment", "sys.api_key", "sys.field_default", "sys.import",
                   "sys.saved_search", "sys.session", "sys.user_setting"}  # fmt: skip
    for model in _concrete(env):
        if not model.startswith(("sys.", "auth.")):
            continue
        for operation in ("create", "write", "unlink"):
            allowed, rule = demo[model]._access_info(operation)
            if allowed:
                assert model in own_records | {"auth.passkey", "auth.oidc_identity"}, model
                assert rule is not None, f"{model}: {operation} of every record"
    for model in ("sys.config", "sys.settings", "sys.cron", "sys.module", "sys.access",
                  "sys.audit", "sys.webhook", "sys.automation_rule", "sys.event",
                  "auth.oidc_provider", "mail.route"):  # fmt: skip
        if model == "mail.route":
            assert not demo[model]._access_info("write")[0]
            continue
        assert not demo[model]._access_info("read")[0], model


# ---------------------------------------------------------------- other users' records
OWN_ONLY = ["sys.session", "sys.api_key", "mail.inbox", "mail.activity", "sys.field_default",
            "sys.saved_search", "sys.user_setting", "sys.attachment"]  # fmt: skip


def test_records_of_other_users_stay_hidden(demo, env):
    clerk = env["auth.user"].search([("login", "=", "clerk")])
    for model in OWN_ONLY:
        field = "user_id" if "user_id" in env[model]._fields else "create_uid"
        theirs = env[model].search([(field, "=", clerk.id)])
        assert theirs, model
        found = _ok(_call(demo, model, "search", args=[[("id", "in", theirs.ids)]]))
        assert found == [], model
        assert _ok(_call(demo, model, "search_count", args=[[(field, "=", clerk.id)]])) == 0
        _refused(_call(demo, model, "read", ids=theirs.ids[:1], args=[["id"]]))
        _refused(_call(demo, model, "write", ids=theirs.ids[:1], args=[{}]))
        _refused(_call(demo, model, "unlink", ids=theirs.ids[:1]))
        _refused(demo.get(f"/api/v1/{model}/{theirs.ids[0]}"))
        listed = _ok(
            demo.get(f"/api/v1/{model}", params={"domain": json.dumps([["id", "in", theirs.ids]])})
        )
        assert listed["records"] == [], model
    message = env["mail.message"].search([("author_id", "=", clerk.id)], limit=1)
    assert message
    _refused(_call(demo, "mail.message", "read", ids=message.ids, args=[["body"]]))


def test_attachments_follow_their_record(demo, env):
    attachment = env["sys.attachment"].search([("res_model", "=", "shop.order")], limit=1)
    assert attachment
    _refused(_call(demo, "sys.attachment", "read", ids=attachment.ids, args=[["name"]]))
    found = _ok(_call(demo, "sys.attachment", "search", args=[[("res_model", "=", "shop.order")]]))
    assert found == []
    _refused(demo.get(f"/web/content/{attachment.id}"))
    order = env["shop.order"].search([], limit=1)
    _refused(_call(demo, "sys.attachment", "create", args=[{
        "name": "planted.txt", "res_model": "shop.order", "res_id": order.id, "content": "eA==",
    }]))  # fmt: skip
    # an attachment of a record demo reads is readable
    contact = env["contact.contact"].search([], limit=1)
    mine = _demo_env(env)["sys.attachment"].create(
        {"name": "card.txt", "res_model": "contact.contact", "res_id": contact.id}
    )
    env.cr.commit()
    assert _ok(_call(demo, "sys.attachment", "read", ids=mine.ids, args=[["name"]]))


# ---------------------------------------------------------------- fields
def _hidden_fields(env: Environment) -> list[tuple[str, str]]:
    demo = _demo_env(env)
    found = []
    for model in _concrete(env):
        cls = env.registry[model]
        if not demo[model]._access_info("read")[0]:
            continue
        for name, field in cls._fields.items():
            if field.private or (field.groups and not demo[model]._user_in_groups(field.groups)):
                found.append((model, name))
    return found


def test_hidden_fields_cannot_be_read_searched_grouped_or_sorted(demo, env):
    hidden = _hidden_fields(env)
    assert ("auth.user", "password_hash") in hidden and ("sys.api_key", "key_hash") in hidden
    for model, name in hidden:
        record_id = _one_id(env, model)
        _refused(_call(demo, model, "read", ids=[record_id], args=[[name]]))
        _refused(_call(demo, model, "search_read", kwargs={"domain": [], "fields": [name]}))
        _refused(_call(demo, model, "search", args=[[(name, "!=", False)]]))
        _refused(_call(demo, model, "search", args=[[]], kwargs={"order": name}))
        _refused(_call(demo, model, "read_group", args=[[], [name]]))
        _refused(
            _call(demo, model, "read_group", args=[[], []], kwargs={"aggregates": [f"{name}:max"]})
        )
        _refused(_call(demo, model, "search_read_spec", kwargs={"spec": {name: {}}}))
        _refused(_call(demo, model, "read_board", args=[{name: {}}, [], ["id"]]))
        _refused(_call(demo, model, "read_board", args=[{"id": {}}, [], [name]]))
        _refused(_call(demo, model, "export_data", ids=[record_id], args=[[name]]))
        _refused(demo.get(f"/api/v1/{model}/{record_id}", params={"fields": name}))
        _refused(demo.get(f"/api/v1/{model}", params={"order": name}))
        _refused(demo.get(f"/api/v1/{model}", params={"domain": f'[["{name}", "!=", false]]'}))
        described = _ok(_call(demo, model, "fields_get"))
        assert name not in described, (model, name)
    # through a relation
    _refused(_call(demo, "auth.user", "search", args=[[("group_ids.user_ids.password_hash",
                                                       "!=", False)]]))  # fmt: skip
    _refused(_call(demo, "sys.session", "search", args=[[("user_id.password_hash", "=", "x")]]))
    copies = _ok(_call(demo, "auth.user", "copy_data", ids=[_demo_env(env).uid]))
    assert all(name not in copies[0] for model, name in hidden if model == "auth.user")


def test_openapi_leaves_out_hidden_fields(demo, env):
    document = _ok(demo.get("/api/v1/openapi.json"))
    schemas = document["components"]["schemas"]
    for model, name in _hidden_fields(env):
        if env.registry[model]._fields[name].private:
            assert name not in schemas[model]["properties"], (model, name)


# ---------------------------------------------------------------- methods and context
def test_internal_methods_and_elevation_are_out_of_reach(demo, env):
    for model, method in [("sys.access", "_snapshot"), ("sys.access", "_load_snapshot"),
                          ("auth.user", "sudo"), ("auth.user", "with_user"),
                          ("auth.user", "with_context"), ("auth.user", "_set_password"),
                          ("auth.user", "filtered"), ("auth.user", "mapped"),
                          ("sys.config", "set_param"), ("sys.config", "get_param"),
                          ("shop.order", "with_delay"), ("sys.job", "_run"),
                          ("auth.user", "_authenticate"), ("sys.api_key", "_generate")]:  # fmt: skip
        _refused(_call(demo, model, method))
    for context in ({"su": True}, {"uid": 1}, {"sudo": True}, {"active_test": False}):
        _refused(_call(demo, "sys.config", "search_read", kwargs={"domain": []},
                       context=context))  # fmt: skip
    other = env["org.company"].create({"name": "Elsewhere"})
    env.cr.commit()
    _refused(_call(demo, "contact.contact", "search", args=[[]],
                   context={"allowed_company_ids": [other.id]}))  # fmt: skip


def test_elevating_methods_check_the_caller_first(demo, env):
    cron = env["sys.cron"].search([], limit=1)
    order = env["shop.order"].search([], limit=1)
    template = env["mail.template"].search([("model", "=", "shop.order")], limit=1)
    delivery = env["sys.webhook.delivery"].create({
        "webhook_id": env["sys.webhook"].search([], limit=1).id, "state": "failed",
    })  # fmt: skip
    rule = env["sys.automation_rule"].create({"name": "Time", "model": "shop.order",
                                              "trigger": "time", "date_field": "date"})  # fmt: skip
    admin = env.ref("base.user_admin")
    clerk_item = env["mail.inbox"].search([("user_id.login", "=", "clerk")], limit=1)
    env.cr.commit()
    jobs_before = env["sys.job"].search_count([])
    _refused(_call(demo, "sys.cron", "run_now", ids=cron.ids))
    _refused(_call(demo, "shop.order", "message_post_with_template", ids=order.ids,
                   args=[template.id]))  # fmt: skip
    _refused(_call(demo, "sys.webhook.delivery", "action_retry", ids=delivery.ids))
    _refused(_call(demo, "sys.automation_rule", "action_check_now", ids=rule.ids))
    _refused(_call(demo, "auth.user", "invite_link", ids=admin.ids))
    _refused(_call(demo, "auth.user", "action_totp_reset", ids=admin.ids))
    _refused(_call(demo, "auth.user", "action_invite", ids=admin.ids))
    _refused(_call(demo, "auth.oidc_provider", "set_secret", ids=[1], args=["x"]))
    _refused(_call(demo, "auth.user", "update_preferences", args=[{"group_ids": [1]}]))
    _refused(_call(demo, "sys.field_default", "set_default",
                   args=["contact.contact", "comment", "x"], kwargs={"scope": "all"}))  # fmt: skip
    _refused(_call(demo, "shop.order", "message_subscribe", ids=order.ids, args=[[1]]))
    _refused(_call(demo, "shop.order", "activity_schedule", ids=order.ids,
                   kwargs={"summary": "x"}))  # fmt: skip
    _refused(_call(demo, "shop.order", "message_post", ids=order.ids, kwargs={"body": "x"}))
    _ok(_call(demo, "mail.inbox", "mark_read", ids=clerk_item.ids))
    env.invalidate_all()
    env.cr.rollback()
    assert not env["mail.inbox"].browse(clerk_item.id).is_read
    assert env["sys.job"].search_count([]) == jobs_before
