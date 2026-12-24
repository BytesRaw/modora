# SPDX-License-Identifier: Apache-2.0
"""P12.8: ``/mcp``, Ora's tools for external agents over the Model Context Protocol
(Streamable HTTP). An MCP client lists the tools and runs a read and a write with a full key;
a read-only key gets the read tools only and cannot write; a key limited to some models stays
within them."""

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

DB = "mcp"


@pytest.fixture(scope="module")
def registry(install_modules) -> Iterator[Registry]:
    with install_modules("ai", "contact", with_demo=True) as registry:
        with registry.environment() as env:
            env["contact.contact"].create({"name": "Acme", "email": "info@acme.example"})
            env["auth.user"].create({"name": "No AI", "login": "noai",
                                     "group_ids": [Command.set([])]})  # fmt: skip
        yield registry


@pytest.fixture(scope="module")
def http(registry) -> Iterator[TestClient]:
    registries = Registries(data_dir=registry.data_dir)
    server = Server(Config.load({}, environ={}), databases=StaticDatabases({DB: registry.database}),
                    registries=registries)  # fmt: skip
    with TestClient(server.app(), headers={"X-Modora-Database": DB}) as client:
        yield client
    registries.close()


@pytest.fixture
def env(registry) -> Iterator[Environment]:
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {}, su=True)
    finally:
        cr.close()


def _key(env: Environment, login: str = "demo", **options: Any) -> str:
    user = env["auth.user"].search([("login", "=", login)])
    key = env["sys.api_key"]._generate(user.id, f"agent {options}", **options)
    env.cr.commit()
    return key


class McpClient:
    """A minimal MCP client for the Streamable HTTP transport."""

    def __init__(self, http: TestClient, key: str) -> None:
        self.http = http
        self.headers = {"Authorization": f"Bearer {key}",
                        "Accept": "application/json, text/event-stream"}  # fmt: skip
        self.ids = 0

    def post(self, message: dict[str, Any]) -> Any:
        return self.http.post("/mcp", content=json.dumps(message), headers=self.headers)

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.ids += 1
        response = self.post({"jsonrpc": "2.0", "id": self.ids, "method": method,
                              "params": params or {}})  # fmt: skip
        assert response.status_code == 200, response.text
        if response.headers["content-type"].startswith("text/event-stream"):
            data = [line[5:] for line in response.text.splitlines() if line.startswith("data:")]
            answer = json.loads(data[-1])
        else:
            answer = response.json()
        assert answer["id"] == self.ids
        return answer

    def initialize(self) -> dict[str, Any]:
        answer = self.request("initialize", {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "test-agent", "version": "1.0"},
        })  # fmt: skip
        self.headers["MCP-Protocol-Version"] = answer["result"]["protocolVersion"]
        notified = self.post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        assert notified.status_code == 202
        return answer["result"]

    def tools(self) -> dict[str, dict[str, Any]]:
        return {tool["name"]: tool for tool in self.request("tools/list")["result"]["tools"]}

    def call(self, name: str, **arguments: Any) -> dict[str, Any]:
        return self.request("tools/call", {"name": name, "arguments": arguments})["result"]


def test_a_full_key_lists_reads_and_writes(http, env):
    client = McpClient(http, _key(env))
    info = client.initialize()
    assert info["protocolVersion"] == "2025-06-18"
    assert info["capabilities"] == {"tools": {"listChanged": False}}
    assert info["serverInfo"]["name"] == "modora" and "list_models" in info["instructions"]
    assert client.request("ping")["result"] == {}

    tools = client.tools()
    assert {"search_records", "describe_model", "update_records", "delete_records"} <= set(tools)
    assert tools["search_records"]["annotations"]["readOnlyHint"] is True
    assert tools["update_records"]["annotations"] == {
        "title": "Update records", "readOnlyHint": False, "openWorldHint": False,
        "destructiveHint": True, "idempotentHint": True}  # fmt: skip
    assert tools["create_record"]["annotations"]["destructiveHint"] is False
    assert tools["search_records"]["inputSchema"]["type"] == "object"

    # a read
    found = client.call("search_records", model="contact.contact",
                        domain=[["name", "=", "Acme"]], fields=["name", "email"])  # fmt: skip
    assert not found["isError"]
    [acme] = found["structuredContent"]["records"]
    assert acme["email"] == "info@acme.example"
    assert json.loads(found["content"][0]["text"]) == found["structuredContent"]
    # a write: runs at once (the client asks its user), audited
    changed = client.call("update_records", model="contact.contact", ids=[acme["id"]],
                          values={"email": "sales@acme.example"})  # fmt: skip
    assert not changed["isError"] and changed["structuredContent"] == {"updated": [acme["id"]]}
    env.invalidate_all()
    assert env["contact.contact"].browse(acme["id"]).email == "sales@acme.example"
    entry = env["sys.audit"].search([("event", "=", "ai")], order="id desc", limit=1)
    assert entry.description == "MCP: update_records" and entry.values["via"] == "mcp"
    # the user's rights still apply: the demo user is no administrator
    refused = client.call("update_records", model="auth.user", ids=[1], values={"name": "X"})
    assert refused["isError"]


def test_a_read_only_key_cannot_write(http, env):
    client = McpClient(http, _key(env, scope="read"))
    client.initialize()
    tools = client.tools()
    assert "search_records" in tools and "read_record" in tools
    assert not {"create_record", "update_records", "delete_records"} & set(tools)
    assert all(tool["annotations"]["readOnlyHint"] for tool in tools.values())
    acme = env["contact.contact"].search([("name", "=", "Acme")])
    for name, arguments in [
        (
            "update_records",
            {"model": "contact.contact", "ids": [acme.id], "values": {"email": "evil@example.com"}},
        ),
        ("delete_records", {"model": "contact.contact", "ids": [acme.id]}),
        ("create_record", {"model": "contact.contact", "values": {"name": "Evil"}}),
    ]:
        result = client.call(name, **arguments)
        assert result["isError"] and "may only read" in result["content"][0]["text"]
    env.invalidate_all()
    assert acme.email != "evil@example.com" and acme.exists()
    assert not env["contact.contact"].search([("name", "=", "Evil")])
    found = client.call("read_record", model="contact.contact", id=acme.id, fields=["name"])
    assert found["structuredContent"]["name"] == "Acme"


def test_a_key_limited_to_some_models(http, env):
    action = env["sys.action"].create([{"name": "Follow", "type": "server",
                                        "res_model": "contact.contact", "method": "message_follow"}])  # fmt: skip
    env.cr.commit()
    client = McpClient(http, _key(env, allowed_models="contact.contact"))
    client.initialize()
    models = json.loads(client.call("list_models")["content"][0]["text"])
    assert [row["model"] for row in models] == ["contact.contact"]
    outside = client.call("search_records", model="org.company")
    assert outside["isError"] and "may not use org.company" in outside["content"][0]["text"]
    assert not client.call("search_records", model="contact.contact")["isError"]
    # neither an action made in Settings nor a dialog gets it out of its models
    acme = env["contact.contact"].search([("name", "=", "Acme")])
    on = {"model": "contact.contact", "ids": [acme.id]}
    followed = client.call("run_action", **on, action="message_follow")
    assert followed["structuredContent"] == {"done": True}
    for name, arguments, model in [
        ("run_action", {**on, "action": f"action:{action.id}"}, "sys.action"),
        ("submit_dialog", {**on, "action": "action_merge_duplicates"}, "contact.merge"),
        ("search_everything", {"text": "Acme"}, "sys.search"),
    ]:
        refused = client.call(name, **arguments)
        assert refused["isError"] and f"may not use {model}" in refused["content"][0]["text"]


def test_a_read_only_key_opens_but_does_not_act(http, env):
    client = McpClient(http, _key(env, scope="read"))
    client.initialize()
    assert {"list_actions", "open_action"} <= set(client.tools())
    assert not {"run_action", "submit_dialog", "import_file", "export_records"} & set(
        client.tools()
    )
    acme = env["contact.contact"].search([("name", "=", "Acme")])
    on = {"model": "contact.contact", "ids": [acme.id]}
    assert not client.call("open_action", **on, action="action_merge_duplicates")["isError"]
    for name in ("open_action", "run_action"):
        assert client.call(name, **on, action="message_follow")["isError"]


def test_protocol_errors_and_access(http, env):
    client = McpClient(http, _key(env))
    client.initialize()
    assert client.request("resources/list")["error"]["code"] == -32601
    assert client.request("tools/call", {"name": "nope"})["error"]["code"] == -32602
    assert client.post({"jsonrpc": "2.0", "id": 9, "result": {}}).status_code == 202
    parse = http.post("/mcp", content=b"{oops", headers=client.headers)
    assert parse.json()["error"]["code"] == -32700
    batch = http.post("/mcp", content=b"[]", headers=client.headers)
    assert batch.json()["error"]["code"] == -32600
    old = http.post("/mcp", content=b"{}", headers={**client.headers,
                                                     "MCP-Protocol-Version": "2023-01-01"})  # fmt: skip
    assert old.status_code == 400
    assert http.get("/mcp", headers=client.headers).status_code == 405
    # a page on another site may not call it with a stolen key
    evil = {**client.headers, "Origin": "https://evil.example"}
    assert http.post("/mcp", content=b"{}", headers=evil).status_code == 403
    # a key is needed, and its user must be allowed to use the assistant
    assert http.post("/mcp", content=b"{}").status_code == 401
    noai = McpClient(http, _key(env, login="noai"))
    response = noai.post({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert response.status_code == 403
