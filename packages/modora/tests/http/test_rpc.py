# SPDX-License-Identifier: Apache-2.0
"""P5.4: ``POST /rpc/<model>/<method>`` and the public-method rules."""

import pytest

from modora.orm import Command


@pytest.fixture
def orders(env):
    env["web.order"].search([("name", "=like", "RPC-%")]).unlink()
    records = env["web.order"].create(
        [
            {"name": "RPC-1", "state": "done", "amount": 10.5, "quantity": 2},
            {"name": "RPC-2", "state": "done", "amount": 7.25},
            {"name": "RPC-3", "state": "draft"},
        ]
    )
    env.cr.commit()
    return records


def test_architecture_curl_example(client, api_key, orders):
    """ARCHITECTURE §8: search_read with an API key."""
    response = client.post(
        "/rpc/web.order/search_read",
        headers={"Authorization": f"Bearer {api_key('admin')}", "Content-Type": "application/json"},
        content=b'{"kwargs": {"domain": [["state","=","done"], ["name","like","RPC-"]],'
        b' "fields": ["name","partner_id","amount"], "limit": 5}}',
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.json() == [
        {"id": orders[0].id, "name": "RPC-1", "partner_id": None, "amount": 10.5},
        {"id": orders[1].id, "name": "RPC-2", "partner_id": None, "amount": 7.25},
    ]


def test_methods_on_records(client, login, rpc, orders, env):
    login(client)
    assert rpc(client, "web.order", "action_done", ids=[orders[2].id]) is True
    env.cr.commit()
    env.invalidate_all()
    assert orders[2].state == "done"
    # positional arguments, recordset results as ids
    created = rpc(client, "web.order", "create", args=[[{"name": "RPC-4"}, {"name": "RPC-5"}]])
    assert len(created) == 2 and all(isinstance(i, int) for i in created)
    drafts = rpc(client, "web.order", "find_drafts")
    assert set(created) <= set(drafts)
    assert rpc(client, "web.order", "search_count", args=[[["name", "like", "RPC-"]]]) == 5
    rows = rpc(client, "web.order", "read", ids=[orders[0].id], args=[["name", "date"]])
    assert rows == [{"id": orders[0].id, "name": "RPC-1", "date": None}]


def test_private_and_unknown_methods(client, login):
    login(client)
    for model, method in [
        ("web.order", "hidden"),  # @api.private
        ("web.order", "_internal"),  # starts with _
        ("web.order", "sudo"),  # private ORM API
        ("web.order", "with_context"),
        ("web.order", "pool"),  # not a method
        ("web.order", "nothing"),
        ("no.model", "search"),
    ]:
        response = client.post(f"/rpc/{model}/{method}", json={})
        assert response.status_code == 404, (model, method)


def test_invalid_calls(client, login):
    login(client)
    assert client.post("/rpc/web.order/search", json={"unknown": 1}).status_code == 400
    assert client.post("/rpc/web.order/search", json={"ids": "x"}).status_code == 400
    too_many = client.post("/rpc/web.order/search_count", json={"args": [[], 1, 2, 3]})
    assert too_many.status_code == 400
    assert "search_count" in too_many.json()["error"]["message"]
    bad_field = client.post("/rpc/web.order/read", json={"args": [["nope"]]})
    assert bad_field.status_code == 400
    assert "invalid field web.order.nope" in bad_field.json()["error"]["message"]
    bad_domain = client.post("/rpc/web.order/search", json={"args": [[["name", "~", 1]]]})
    assert bad_domain.status_code == 400


def test_access_rules_apply(client, login, orders):
    login(client)
    response = client.post("/rpc/auth.group/create", json={"args": [{"name": "Hackers"}]})
    assert response.status_code == 403
    assert response.json()["error"]["type"] == "AccessError"
    secret = client.post("/rpc/web.order/read", json={"ids": [orders[0].id], "args": [["secret"]]})
    assert secret.status_code == 403  # groups="base.group_admin"


def test_context(client, login, rpc, env):
    login(client)
    company = env.ref("base.main_company")
    other = env["org.company"].create({"name": "Other Co"})
    env.cr.commit()
    ok = rpc(client, "web.order", "search_count", args=[[]],
             context={"allowed_company_ids": [company.id]})  # fmt: skip
    assert isinstance(ok, int)
    forbidden = client.post(
        "/rpc/web.order/search_count",
        json={"args": [[]], "context": {"allowed_company_ids": [other.id]}},
    )
    assert forbidden.status_code == 403
    with_archived = rpc(
        client, "auth.user", "search_count", args=[[]], context={"active_test": False}
    )
    assert with_archived > rpc(client, "auth.user", "search_count", args=[[]])


def test_the_companies_a_user_may_choose_are_current(client, login, env):
    """They are kept between requests (P20.6): every way to change them counts at once."""
    login(client)
    user = env["auth.user"].search([("login", "=", "demo")])

    def allowed(company) -> bool:
        env.cr.commit()
        env.invalidate_all()
        response = client.post(
            "/rpc/web.order/search_count",
            json={"args": [[]], "context": {"allowed_company_ids": [company.id]}},
        )
        assert response.status_code in (200, 403)
        return response.status_code == 200

    company = env["org.company"].create({"name": "Second Co"})
    assert not allowed(company)
    user.company_ids += company
    assert allowed(company)
    user.write({"company_ids": [("unlink", company.id, 0)]})
    assert not allowed(company)
    company.user_ids += user  # from the other side
    assert allowed(company)
    company.active = False
    assert not allowed(company)
    company.active = True
    assert allowed(company)
    company.user_ids -= user
    assert not allowed(company)


def test_x2many_commands_over_rpc(client, login, rpc, env):
    login(client)
    [order_id] = rpc(
        client, "web.order", "create",
        args=[[{"name": "RPC-lines", "line_ids": [["create", 0, {"product": "Pen", "price": 2.5}],
                                                  ["create", 0, {"product": "Ink", "price": 4}]]}]],
    )  # fmt: skip
    env.invalidate_all()
    order = env["web.order"].browse(order_id)
    assert order.total == 6.5
    rpc(client, "web.order", "write", ids=[order_id],
        args=[{"line_ids": [list(Command.delete(order.line_ids[0].id))]}])  # fmt: skip
    env.cr.commit()
    env.invalidate_all()
    assert order.line_ids.mapped("product") == ["Ink"]
