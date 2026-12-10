# SPDX-License-Identifier: Apache-2.0
"""P11.11: inbound webhooks, and subscriptions picked up by a server's registry."""

from __future__ import annotations

import pytest

from modora.addons.base.models.sys_event import SIGNATURE_HEADER, sign
from modora.exceptions import ValidationError
from modora.tools import json as fast_json


@pytest.fixture
def hook(env):
    found = env["sys.webhook.inbound"].create(
        {"name": "Orders in", "model": "web.order", "method": "receive_order",
         "user_id": env.ref("base.user_demo").id}
    )  # fmt: skip
    env.cr.commit()
    yield found
    found.unlink()
    env["web.order"].search([("name", "like", "Hooked%")]).unlink()
    env.cr.commit()


def _post(client, hook, payload, secret=None):
    body = fast_json.dumps(payload)
    headers = {"Content-Type": "application/json",
               SIGNATURE_HEADER: sign(secret or hook.secret, body)}  # fmt: skip
    return client.post(f"/web/hooks/{hook.token}", content=body, headers=headers)


def test_inbound_webhook_calls_the_method_as_its_user(client, env, hook):
    response = _post(client, hook, {"name": "Hooked 1", "qty": 3})
    assert response.status_code == 200, response.text
    order_id = response.json()["result"]
    env.invalidate_all()
    order = env["web.order"].browse(order_id)
    assert (order.name, order.quantity) == ("Hooked 1", 3)
    assert order.create_uid == env.ref("base.user_demo")
    assert (hook.call_count, bool(hook.last_call)) == (1, True)
    assert f"/web/hooks/{hook.token}?db=" in hook.url


def test_inbound_webhook_refuses_bad_requests(client, env, hook):
    assert _post(client, hook, {"name": "Hooked 2"}, secret="wrong").status_code == 401
    no_signature = client.post(f"/web/hooks/{hook.token}", json={"name": "Hooked 3"})
    assert no_signature.status_code == 401
    unknown = client.post("/web/hooks/nope", json={})
    assert unknown.status_code == 404
    env.invalidate_all()
    assert not env["web.order"].search([("name", "like", "Hooked%")])
    assert hook.call_count == 0


def test_only_automatable_methods(env):
    with pytest.raises(ValidationError, match="automatable"):
        env["sys.webhook.inbound"].create(
            {"name": "Bad", "model": "web.order", "method": "action_done"}
        )
    env.cr.rollback()


def test_subscriptions_reach_the_server_registry(client, env, login, rpc):
    hook = env["sys.webhook"].create(
        {"name": "Orders", "url": "http://127.0.0.1:9/", "model": "web.order", "on_create": True}
    )
    env.cr.commit()  # bumps the stamp: the server's registry syncs on its next request
    try:
        login(client, "admin", "admin-secret")
        [order_id] = rpc(client, "web.order", "create", args=[{"name": "Seen"}])
        env.invalidate_all()
        events = env["sys.event"].search([("model", "=", "web.order")])
        assert [(e.event, e.res_ids) for e in events] == [("create", [order_id])]
    finally:
        hook.unlink()
        env["sys.event"].search([]).unlink()
        env["web.order"].search([("name", "=", "Seen")]).unlink()
        env.cr.commit()


def test_automation_rule_triggered_by_a_webhook(client, env):
    from modora.data import Command
    from modora.tests import run_jobs

    rule = env["sys.automation_rule"].create({
        "name": "Mark paid", "model": "web.order", "trigger": "webhook",
        "action_ids": [Command.create({"kind": "set_values", "values": {"paid": True}})],
    })  # fmt: skip
    orders = env["web.order"].create([{"name": "Hooked A"}, {"name": "Hooked B"}])
    env.cr.commit()
    try:
        response = _post(client, rule, {"ids": orders.ids})
        assert response.status_code == 200, response.text
        assert response.json()["result"] == {"queued": 1, "records": 2}
        assert _post(client, rule, {"ids": "nope"}).status_code in (400, 422)
        env.invalidate_all()
        run_jobs(env)
        assert orders.mapped("paid") == [True, True]
        assert rule.run_ids.state == "done"
    finally:
        rule.unlink()
        orders.unlink()
        env.cr.commit()
