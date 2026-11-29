# SPDX-License-Identifier: Apache-2.0
"""P7.1: the bus (``sys.bus``), its hub threads and the ``/websocket`` endpoint."""

from __future__ import annotations

import threading
from datetime import timedelta

import pytest
import sqlalchemy as sa
from starlette.websockets import WebSocketDisconnect

from modora.bus import BusHub
from modora.tests import assert_query_count


def _count(registry, channel: str) -> int:
    with registry.database.engine.connect() as conn:
        return conn.execute(
            sa.text("SELECT count(*) FROM sys_bus WHERE channel = :c"), {"c": channel}
        ).scalar()


def test_messages_are_inserted_on_commit_only(databases):
    registry = databases["one"]
    with registry.environment() as env:
        env["sys.bus"]._send("test:commit", "ping", {"n": 1})
        assert _count(registry, "test:commit") == 0  # not before the commit
    assert _count(registry, "test:commit") == 1
    cr = registry.cursor()
    try:
        from modora.orm import Environment

        Environment(cr, 1, {}, su=True)["sys.bus"]._send("test:rollback", "ping")
        cr.rollback()
        cr.commit()
    finally:
        cr.close()
    assert _count(registry, "test:rollback") == 0


def test_messages_of_a_transaction_are_one_insert(databases):
    registry = databases["one"]
    cr = registry.cursor()
    try:
        from modora.orm import Environment

        env = Environment(cr, 1, {}, su=True)
        for n in range(25):
            env["sys.bus"]._send("test:batch", "ping", n)
        expected = 2 if cr.dialect == "postgresql" else 1  # INSERT (+ pg_notify)
        with assert_query_count(cr, expected):
            cr.precommit.run()
        cr.rollback()
    finally:
        cr.close()


def test_hub_delivers_committed_messages_to_subscribers(databases):
    registry = databases["one"]
    hub = BusHub(registry.database, interval=0.05)
    received: list[dict] = []
    other: list[dict] = []
    arrived = threading.Event()

    def mine(messages):
        received.extend(messages)
        arrived.set()

    subscription = hub.subscribe(["test:hub"], mine)
    hub.subscribe(["test:elsewhere"], other.extend)
    try:
        with registry.environment() as env:
            env["sys.bus"]._send("test:hub", "greeting", {"text": "hello"})
            env["sys.bus"]._send("test:nobody", "greeting", {"text": "lost"})
        assert arrived.wait(10), "the hub did not deliver the message"
        assert [(m["channel"], m["type"], m["payload"]) for m in received] == [
            ("test:hub", "greeting", {"text": "hello"})
        ]
        assert other == []
        assert hub.poll() == 0  # already delivered messages are not sent twice
        subscription.update(["test:hub", "test:more"])
        arrived.clear()
        with registry.environment() as env:
            env["sys.bus"]._send("test:more", "x")
        assert arrived.wait(10)
        assert received[-1]["channel"] == "test:more"
    finally:
        hub.stop()


def _user_id(databases, login: str) -> int:
    with databases["one"].environment() as env:
        return env["auth.user"].search([("login", "=", login)]).id


def test_websocket_pushes_messages_of_allowed_channels(client, login, databases):
    login(client, "demo", "demo")
    uid = _user_id(databases, "demo")
    with client.websocket_connect("/websocket") as ws:
        ws.send_json({"subscribe": [f"user:{uid}", "user:1", "broadcast"]})
        reply = ws.receive_json()
        assert reply["event"] == "subscribed"
        assert reply["channels"] == [f"user:{uid}", "broadcast"]  # not another user's channel
        with databases["one"].environment() as env:
            env["sys.bus"]._send("user:1", "secret", "for the admin")
            env["sys.bus"]._send(f"user:{uid}", "notification", {"title": "Hi"})
        frame = ws.receive_json()
        assert frame["event"] == "messages"
        assert [(m["channel"], m["type"]) for m in frame["messages"]] == [
            (f"user:{uid}", "notification")
        ]
        # a client that reconnects with the last id it saw gets what it missed
        last = frame["messages"][-1]["id"]
        with databases["one"].environment() as env:
            env["sys.bus"]._send(f"user:{uid}", "missed", 1)
    with client.websocket_connect("/websocket") as ws:
        ws.send_json({"subscribe": [f"user:{uid}"], "last": last})
        assert ws.receive_json()["event"] == "subscribed"
        frame = ws.receive_json()
        assert [m["type"] for m in frame["messages"]] == ["missed"]


def test_websocket_authentication(client, login, api_key):
    with pytest.raises(WebSocketDisconnect) as closed, client.websocket_connect("/websocket"):
        pass
    assert closed.value.code == 4401
    key = api_key("demo")
    with client.websocket_connect("/websocket", headers={"Authorization": f"Bearer {key}"}) as ws:
        ws.send_json({"subscribe": ["broadcast"]})
        assert ws.receive_json()["channels"] == ["broadcast"]
    login(client, "demo", "demo")
    with (
        pytest.raises(WebSocketDisconnect) as closed,
        client.websocket_connect("/websocket", headers={"Origin": "https://evil.example"}),
    ):
        pass
    assert closed.value.code == 4403
    with client.websocket_connect("/websocket", headers={"Origin": "http://testserver"}) as ws:
        ws.send_json({"nonsense": True})
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
        assert closed.value.code == 4400


def test_poll_over_rpc(client, login, rpc, databases):
    login(client, "demo", "demo")
    uid = _user_id(databases, "demo")
    start = rpc(client, "sys.bus", "poll", args=[[f"user:{uid}"]])
    assert start["messages"] == []
    with databases["one"].environment() as env:
        env["sys.bus"]._send(f"user:{uid}", "polled", {"ok": True})
    result = rpc(client, "sys.bus", "poll", args=[[f"user:{uid}", "user:1"], start["last"]])
    assert result["channels"] == [f"user:{uid}"]
    assert [(m["type"], m["payload"]) for m in result["messages"]] == [("polled", {"ok": True})]
    assert result["last"] == result["messages"][-1]["id"]


def test_gc_deletes_old_messages(databases):
    registry = databases["one"]
    with registry.environment() as env:
        env["sys.bus"]._send("test:gc", "old")
    with registry.environment() as env:
        assert env["sys.bus"]._gc(timedelta(hours=1)) >= 0
        assert _count(registry, "test:gc") == 1
        assert env["sys.bus"]._gc(timedelta(seconds=-60)) >= 1
    assert _count(registry, "test:gc") == 0
