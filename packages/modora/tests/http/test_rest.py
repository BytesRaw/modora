# SPDX-License-Identifier: Apache-2.0
"""P5.6: REST ``/api/v1`` and the generated OpenAPI document."""

import json

import pytest


@pytest.fixture
def bearer(api_key):
    return {"Authorization": f"Bearer {api_key('demo')}"}


def test_changes_of_others_are_not_overwritten(client, bearer):
    created = client.post("/api/v1/web.order", json={"name": "Shared"}, headers=bearer)
    url = f"/api/v1/web.order/{created.json()['id']}"
    first = client.get(url, headers=bearer).headers["etag"]
    assert first == created.headers["etag"]
    mine = client.patch(url, json={"quantity": 1}, headers={**bearer, "If-Match": first})
    assert mine.status_code == 200
    second = mine.headers["etag"]
    assert second != first
    # somebody who read it before my change
    late = client.patch(url, json={"quantity": 2}, headers={**bearer, "If-Match": first})
    assert late.status_code == 412
    assert late.json()["error"]["type"] == "PreconditionFailed"
    assert client.delete(url, headers={**bearer, "If-Match": first}).status_code == 412
    current = client.get(f"{url}?fields=quantity", headers=bearer)
    assert (current.json()["quantity"], current.headers["etag"]) == (1, second)
    # any of several, any at all, or not asked
    several = client.patch(url, json={"quantity": 3},
                           headers={**bearer, "If-Match": f"{first}, {second}"})  # fmt: skip
    assert several.status_code == 200
    assert client.patch(url, json={"quantity": 4}, headers=bearer).status_code == 200
    assert client.delete(url, headers={**bearer, "If-Match": "*"}).status_code == 204


def test_crud(client, bearer, env):
    created = client.post(
        "/api/v1/web.order", json={"name": "REST-1", "amount": 3.5}, headers=bearer
    )
    assert created.status_code == 201
    record = created.json()
    assert record["name"] == "REST-1" and record["amount"] == 3.5 and record["state"] == "draft"
    assert created.headers["location"] == f"/api/v1/web.order/{record['id']}"
    url = f"/api/v1/web.order/{record['id']}"
    assert client.get(url, headers=bearer).json()["name"] == "REST-1"
    assert client.get(f"{url}?fields=name,state", headers=bearer).json() == {
        "id": record["id"], "name": "REST-1", "state": "draft",
    }  # fmt: skip
    patched = client.patch(url, json={"state": "done", "quantity": 4}, headers=bearer)
    assert patched.status_code == 200
    assert (patched.json()["state"], patched.json()["quantity"]) == ("done", 4)
    assert client.delete(url, headers=bearer).status_code == 204
    assert client.get(url, headers=bearer).status_code == 404
    assert client.delete(url, headers=bearer).status_code == 404
    many = client.post("/api/v1/web.order", json=[{"name": "REST-2"}, {"name": "REST-3"}],
                       headers=bearer)  # fmt: skip
    assert [row["name"] for row in many.json()] == ["REST-2", "REST-3"]
    assert "location" not in many.headers


def test_search(client, bearer, env):
    env["web.order"].search([("name", "=like", "LIST-%")]).unlink()
    env["web.order"].create([{"name": f"LIST-{i}", "quantity": i} for i in range(5)])
    env.cr.commit()
    domain = json.dumps([["name", "=like", "LIST-%"]])
    page = client.get(
        "/api/v1/web.order",
        params={"domain": domain, "fields": "name,quantity", "limit": 2, "order": "quantity desc"},
        headers=bearer,
    ).json()
    assert page["count"] == 5 and (page["limit"], page["offset"]) == (2, 0)
    assert [r["name"] for r in page["records"]] == ["LIST-4", "LIST-3"]
    assert set(page["records"][0]) == {"id", "name", "quantity"}
    last = client.get("/api/v1/web.order", params={"domain": domain, "fields": "name",
                                                   "offset": 4, "limit": 2}, headers=bearer)  # fmt: skip
    assert last.json()["count"] == 5 and len(last.json()["records"]) == 1
    everything = client.get("/api/v1/web.order", params={"domain": domain}, headers=bearer).json()
    assert everything["count"] == 5
    assert "label" in everything["records"][0]  # computed fields too, without fields=


def test_errors(client, bearer):
    assert client.get("/api/v1/no.model", headers=bearer).status_code == 404
    assert client.get("/api/v1/web.order?limit=x", headers=bearer).status_code == 400
    assert client.get("/api/v1/web.order?limit=5000", headers=bearer).status_code == 400
    assert client.get("/api/v1/web.order?domain=nope", headers=bearer).status_code == 400
    unknown = client.get("/api/v1/web.order?fields=name,nope", headers=bearer)
    assert unknown.status_code == 400 and "nope" in unknown.json()["error"]["message"]
    assert client.get("/api/v1/web.order?order=name%20sideways", headers=bearer).status_code == 400
    assert client.post("/api/v1/web.order", json="x", headers=bearer).status_code == 400
    invalid = client.post("/api/v1/web.order", json={"name": "x", "state": "lost"}, headers=bearer)
    assert invalid.status_code == 422
    assert client.post("/api/v1/auth.group", json={"name": "x"}, headers=bearer).status_code == 403
    assert client.get("/api/v1/web.order").status_code == 401


def test_openapi(client, bearer, server, databases):
    document = client.get("/api/v1/openapi.json", headers=bearer).json()
    assert document["openapi"] == "3.1.0"
    schema = document["components"]["schemas"]["web.order"]
    props = schema["properties"]
    assert props["name"]["type"] == ["string", "null"]
    assert props["state"]["enum"] == ["draft", "done", None]
    assert props["partner_id"]["type"] == ["integer", "null"]
    assert props["line_ids"] == {"type": "array", "items": {"type": "integer"}, "title": "Line"}
    assert props["deadline"]["format"] == "date-time"
    assert props["total"]["readOnly"] is True and props["create_date"]["readOnly"] is True
    assert "password_hash" not in document["components"]["schemas"]["auth.user"]["properties"]
    assert "/api/v1/web.order/{id}" in document["paths"]
    assert set(document["paths"]["/api/v1/web.order"]) == {"get", "post"}
    # built once per registry: a module install (new registry) gives a new document
    registry = server.registry("one")
    assert registry.cache["http.openapi"]
    assert (
        client.get("/api/v1/openapi.json", headers=bearer).content == registry.cache["http.openapi"]
    )
    assert "web.order" not in [
        name for name, cls in registry.items() if cls._abstract
    ]  # concrete models only
