# SPDX-License-Identifier: Apache-2.0
"""Fields without code over HTTP: another process sees a new field on its next request, and
REST reads, writes and describes every kind."""

from __future__ import annotations

import base64
from collections.abc import Iterator

import pytest
from starlette.testclient import TestClient

from modora.config import Config
from modora.http import Server, StaticDatabases
from modora.modules import Registries
from modora.orm import Environment
from modora.tools import json

ORDERS = "/api/v1/shop.order"
PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 20).decode()


@pytest.fixture
def client(install_modules) -> Iterator[tuple[TestClient, Environment]]:
    with install_modules("shop") as registry:
        registries = Registries(data_dir=registry.data_dir)  # its own, as other processes have
        server = Server(
            Config.load({}, environ={}),
            databases=StaticDatabases({"db": registry.database}),
            registries=registries,
        )
        with registry.environment() as env:
            env.ref("base.user_admin").write({"password": "admin-secret"})
        cr = registry.cursor()
        with TestClient(server.app(), headers={"X-Modora-Database": "db"}) as http:
            login = {"login": "admin", "password": "admin-secret"}
            found = http.post("/web/session/login", json=login)
            http.headers["X-CSRF-Token"] = found.json()["csrf_token"]
            yield http, Environment(cr, 1, {}, su=True)
        cr.close()
        registries.close()


def test_rest_knows_every_kind(client) -> None:
    http, env = client
    who = env["contact.contact"].create({"name": "Ada", "email": "ada@example.com"})
    tag = env["contact.tag"].create({"name": "Red"})
    assert "custom_boxes" not in http.get("/api/v1/openapi.json").text
    kinds = {"integer": "Boxes", "monetary": "Deposit", "text": "Remarks", "html": "Story",
             "datetime": "Delivery", "email": "Mail", "phone": "Phone", "url": "Site",
             "image": "Photo", "binary": "Paper", "date": "Day", "boolean": "Gift"}  # fmt: skip
    rows = [{"field_type": kind, "string": label} for kind, label in kinds.items()]
    rows += [
        {"field_type": "many2many", "string": "Tags", "relation": "contact.tag"},
        {"field_type": "many2one", "string": "Courier", "relation": "contact.contact"},
        {"field_type": "related", "string": "Who", "related": "customer_id.email"},
        {"field_type": "number", "string": "Pieces", "formula": "sum(line_ids.quantity) * 2"},
    ]
    env["sys.custom_field"].create([{"model": "shop.order", **row} for row in rows])
    env.cr.commit()
    schema = http.get("/api/v1/openapi.json").json()["components"]["schemas"]["shop.order"]
    assert schema["properties"]["custom_boxes"]["type"] == ["integer", "null"] or (
        schema["properties"]["custom_boxes"]["type"] == "integer"
    )
    assert "custom" not in schema["properties"]
    values = {
        "custom_boxes": 4, "custom_deposit": 12.5, "custom_remarks": "a\nb",
        "custom_story": "<p>Hi</p>", "custom_delivery": "2026-03-01 10:30:00",
        "custom_mail": "x@example.com", "custom_phone": "+966 1", "custom_day": "2026-03-01",
        "custom_site": "https://example.com", "custom_gift": True,
    }  # fmt: skip
    links = {"custom_tags": [tag.id], "custom_courier": who.id, "custom_photo": PNG,
             "custom_paper": PNG}  # fmt: skip
    made = http.post(ORDERS, json={
        "customer_id": who.id, **values, **links,
        "line_ids": [["create", 0, {"product": "Tea", "quantity": 3, "price": 2}]],
    })  # fmt: skip
    assert made.status_code == 201, made.text
    names = ",".join([*values, *links, "custom_who", "custom_pieces"])
    url = f"{ORDERS}/{made.json()['id']}"
    seen = http.get(url, params={"fields": names}).json()
    values["custom_delivery"] = "2026-03-01T10:30:00"  # as JSON has them
    assert {name: seen[name] for name in values} == values
    assert (seen["custom_pieces"], seen["custom_who"]) == (6, "ada@example.com")
    assert seen["custom_tags"] == [tag.id]
    domain = json.dumps([["custom_tags", "in", [tag.id]], ["custom_pieces", ">", 5]]).decode()
    found = http.get(ORDERS, params={"domain": domain, "fields": "id"}).json()
    assert [row["id"] for row in found["records"]] == [seen["id"]]
    assert http.patch(url, json={"custom_boxes": 5}).status_code == 200
    assert http.get(url, params={"fields": "custom_boxes"}).json()["custom_boxes"] == 5
    refused = http.patch(url, json={"custom_pieces": 1})
    assert refused.status_code == 400 and "Pieces" in refused.text
