# SPDX-License-Identifier: Apache-2.0
"""P7.1: the bus (``sys.bus``), its hub threads and the ``/websocket`` endpoint."""

from __future__ import annotations

import threading
import time
from datetime import timedelta

import pytest
import sqlalchemy as sa
from starlette.websockets import WebSocketDisconnect

from modora.bus import BusHub
from modora.orm import SUPERUSER_ID, Environment, fields
from modora.presence import GRACE, beat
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
        env = Environment(cr, 1, {}, su=True)
        for n in range(25):
            env["sys.bus"]._send("test:batch", "ping", n)
        with assert_query_count(cr, 1):  # the notification of PostgreSQL included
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
        assert arrived.wait(30), "the hub did not deliver the message"
        assert [(m["channel"], m["type"], m["payload"]) for m in received] == [
            ("test:hub", "greeting", {"text": "hello"})
        ]
        assert other == []
        assert hub.poll() == 0  # already delivered messages are not sent twice
        subscription.update(["test:hub", "test:more"])
        arrived.clear()
        with registry.environment() as env:
            env["sys.bus"]._send("test:more", "x")
        assert arrived.wait(30)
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


def test_the_answer_comes_before_messages_sent_meanwhile(client, login, databases, monkeypatch):
    from modora.http import websocket

    login(client, "demo", "demo")
    subscribe = websocket._subscribe

    def slow(*args):
        found = subscribe(*args)
        with databases["one"].environment() as env:  # the channel is followed, not yet answered
            env["sys.bus"]._send("broadcast", "early", 1)
        time.sleep(0.5)
        return found

    monkeypatch.setattr(websocket, "_subscribe", slow)
    with client.websocket_connect("/websocket") as ws:
        ws.send_json({"subscribe": ["broadcast"]})
        assert ws.receive_json()["event"] == "subscribed"
        assert [m["type"] for m in ws.receive_json()["messages"]] == ["early"]


def _refused(client, **options) -> int:
    """The code a connection is closed with. It is opened first: a browser is told no reason for
    one that never opened, and would try again for ever."""
    with client.websocket_connect("/websocket", **options) as ws:
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
        return closed.value.code


def test_websocket_authentication(client, login, api_key):
    assert _refused(client) == 4401
    key = api_key("demo")
    with client.websocket_connect("/websocket", headers={"Authorization": f"Bearer {key}"}) as ws:
        ws.send_json({"subscribe": ["broadcast"]})
        assert ws.receive_json()["channels"] == ["broadcast"]
    login(client, "demo", "demo")
    assert _refused(client, headers={"Origin": "https://evil.example"}) == 4403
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
        env["sys.bus"]._send("test:gc-last", "new")
        env.cr.precommit.run()
        last = env["sys.bus"]._last_id()
    with registry.environment() as env:
        assert env["sys.bus"]._gc(timedelta(hours=1)) >= 0
        assert _count(registry, "test:gc") == 1
        assert env["sys.bus"]._gc(timedelta(seconds=-60)) >= 1
    assert _count(registry, "test:gc") == 0
    # the last one stays, so that its number is not given again
    with registry.environment() as env:
        assert env["sys.bus"]._last_id() >= last


# ---------------------------------------------------------------- presence and revocation
def _states(registry) -> dict[str, str]:
    with registry.environment() as env:
        return env["sys.presence"].who()


def test_presence_is_one_statement_per_state_and_expires(databases):
    registry = databases["one"]
    demo = _user_id(databases, "demo")
    try:
        # a deleted user who is still connected does not stop the others
        assert beat(registry.database, {1, demo, 999_999}, {1}) == {1: "online", demo: "away"}
        assert _states(registry) == {"1": "online", str(demo): "away"}
        assert beat(registry.database, {1, demo}, {1}) == {}  # nothing changed, nothing told
        assert beat(registry.database, {demo}, {demo}) == {demo: "online"}
        with registry.environment() as env:  # as if 1 had not been heard of for a while
            old = fields.Datetime.now() - GRACE - timedelta(seconds=5)
            env["sys.presence"].search([("user_id", "=", 1)]).write({"seen": old, "used": old})
        assert _states(registry) == {str(demo): "online"}
        assert beat(registry.database, {demo}, {demo}) == {1: "offline"}
        with registry.environment() as env:
            told = [m.message for m in env["sys.bus"].search([("channel", "=", "presence")])]
        assert [m["payload"] for m in told] == [
            {"1": "online", str(demo): "away"}, {str(demo): "online"}, {"1": "offline"},
        ]  # fmt: skip
    finally:
        with registry.environment() as env:
            env["sys.presence"].search([]).unlink()
            env["sys.bus"].search([("channel", "=", "presence")]).unlink()


def test_websocket_tells_who_is_online(client, login, databases):
    login(client, "demo", "demo")
    uid = _user_id(databases, "demo")
    with client.websocket_connect("/websocket") as ws:
        ws.send_json({"subscribe": ["presence"]})
        assert ws.receive_json()["channels"] == ["presence"]
        ws.send_json({"presence": "online"})
        [message] = ws.receive_json()["messages"]
        assert message["type"] == "presence/changed"
        assert message["payload"][str(uid)] == "online"
    with databases["one"].environment() as env:
        env["sys.presence"].search([]).unlink()


def test_who_looks_at_modora_right_now(client, login, databases):
    """Known within a second or two when they turn to another window, hide the page or close it,
    while others see them online a little longer."""
    registry = databases["one"]
    login(client, "demo", "demo")
    uid = _user_id(databases, "demo")

    def looking(expected: bool) -> bool:
        until = time.monotonic() + 6
        while time.monotonic() < until:
            with registry.environment() as env:
                if (uid in env["sys.presence"]._looking([1, uid])) is expected:
                    return True
            time.sleep(0.05)
        return False

    try:
        with client.websocket_connect("/websocket") as ws:
            ws.send_json({"subscribe": ["broadcast"]})
            ws.receive_json()
            ws.send_json({"presence": "online"})  # a page of an earlier release
            assert looking(True)
            ws.send_json({"presence": "online", "looking": False})  # a window beside another
            assert looking(False)
            assert _states(registry)[str(uid)] == "online"
            ws.send_json({"presence": "online", "looking": True})
            assert looking(True)
            ws.send_json({"presence": "away", "looking": False})
            assert looking(False)
            ws.send_json({"presence": "online", "looking": True})
            assert looking(True)
        assert looking(False)  # the page was closed, the last one of this process
        assert _states(registry)[str(uid)] == "online"
    finally:
        with registry.environment() as env:
            env["sys.presence"].search([]).unlink()


def test_looking_in_another_process_and_after_a_crash(databases):
    registry = databases["one"]
    demo = _user_id(databases, "demo")

    def looking() -> set[int]:
        with registry.environment() as env:
            return env["sys.presence"]._looking([1, demo])

    try:
        beat(registry.database, {1, demo}, {1, demo}, {demo})
        assert looking() == {demo}
        beat(registry.database, {demo}, set(), set())  # a hidden page in another process
        assert looking() == {demo}
        beat(registry.database, {demo}, set(), set(), {demo})  # it was this one's
        assert looking() == set()
        beat(registry.database, {demo}, {demo}, {demo})
        with registry.environment() as env:  # a process that died says nothing any more
            old = fields.Datetime.now() - GRACE - timedelta(seconds=5)
            env["sys.presence"].search([]).write({"seen": old, "used": old})
        assert looking() == set()
    finally:
        with registry.environment() as env:
            env["sys.presence"].search([]).unlink()
            env["sys.bus"].search([("channel", "=", "presence")]).unlink()


def test_a_message_sent_as_the_hub_starts_does_not_wait(databases, monkeypatch):
    """Committed after the first read, before the hub waits: PostgreSQL has to wake it."""
    registry = databases["one"]
    if registry.database.dialect != "postgresql":
        pytest.skip("PostgreSQL only")
    hub = BusHub(registry.database, interval=20)
    arrived, sent = threading.Event(), []

    keep_presence = hub._keep_presence

    def between():
        keep_presence()
        if not sent:
            sent.append(True)
            with registry.environment() as env:
                env["sys.bus"]._send("test:start", "ping")

    monkeypatch.setattr(hub, "_keep_presence", between)
    hub.subscribe(["test:start"], lambda _messages: arrived.set())
    try:
        assert arrived.wait(8), "the message waited for the next poll"
    finally:
        hub.stop()


def test_a_revoked_channel_is_heard_no_more(databases):
    registry = databases["one"]
    hub = BusHub(registry.database, interval=30)
    got: dict[int, list[str]] = {1: [], 2: []}
    for uid, received in got.items():
        hub.subscribe(
            ["test:room"], lambda found, r=received: r.extend(m["type"] for m in found), uid
        )
    try:
        with registry.environment() as env:
            bus = env["sys.bus"]
            bus._send("test:room", "before")
            bus._revoke([2], "test:room")
            bus._send("test:room", "after")
        hub.poll()
        assert got == {1: ["before", "after"], 2: ["before"]}
        assert hub.revocations == 1
    finally:
        hub.stop()


def test_a_page_opens_a_record_as_it_follows_it(client, login, databases):
    """The others hear of it without a request of its own."""
    login(client, "demo", "demo")
    uid = _user_id(databases, "demo")
    with databases["one"].environment() as env:
        order = env["web.order"].create({"name": "OPEN-1"})
        channel = f"record:web.order:{order.id}"
        name = env["auth.user"].browse(uid).display_name
    hidden = "record:web.order:999999"
    with (
        client.websocket_connect("/websocket") as other,
        client.websocket_connect("/websocket") as page,
    ):
        other.send_json({"subscribe": [channel]})
        assert other.receive_json()["channels"] == [channel]
        page.send_json({"subscribe": [channel, hidden, "broadcast"], "client": "page-7",
                        "open": [channel, hidden, "broadcast"]})  # fmt: skip
        assert sorted(page.receive_json()["channels"]) == ["broadcast", channel]
        [message] = other.receive_json()["messages"]
        assert (message["channel"], message["type"]) == (channel, "record/presence")
        assert message["payload"] == {"uid": uid, "name": name, "state": "open", "client": "page-7"}
        # following something else does not say it again
        before = _count(databases["one"], channel)
        page.send_json({"subscribe": [channel], "client": "page-7"})
        while page.receive_json()["event"] != "subscribed":
            pass
        assert _count(databases["one"], channel) == before
    assert _count(databases["one"], hidden) == 0
    with client.websocket_connect("/websocket") as ws:
        ws.send_json({"subscribe": [], "open": "record:web.order:1"})
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
        assert closed.value.code == 4400


def test_a_page_opens_a_record_while_others_write(client, login, databases, monkeypatch):
    """A write between what the socket reads and what it announces does not end the connection
    (SQLite refuses to write after reading what is out of date by then)."""
    login(client, "demo", "demo")
    registry = databases["one"]
    with registry.environment() as env:
        channel = f"record:web.order:{env['web.order'].create({'name': 'OPEN-2'}).id}"
    from modora.addons.base.models.sys_bus import SysBus

    since, writers = SysBus._since, []

    def write():
        with registry.environment() as env:
            env["sys.bus"]._send("test:meanwhile", "ping")

    def slow(self, channels, last):
        found = since(self, channels, last)
        writers.append(threading.Thread(target=write))
        writers[-1].start()
        writers[-1].join(1)  # done, or waiting for this transaction
        return found

    monkeypatch.setattr(SysBus, "_since", slow)
    before = _count(registry, "test:meanwhile")
    with client.websocket_connect("/websocket") as page:
        page.send_json({"subscribe": [channel], "open": [channel], "client": "page-8"})
        assert page.receive_json()["channels"] == [channel]
    assert writers
    for writer in writers:
        writer.join(20)
    assert _count(registry, channel) == 1
    assert _count(registry, "test:meanwhile") == before + len(writers)


def test_a_session_that_ended_follows_nothing_more(client, login, databases):
    """The process keeps what a session authenticates; ending it is seen at once."""
    login(client, "demo", "demo")
    with client.websocket_connect("/websocket") as ws:
        ws.send_json({"subscribe": ["broadcast"]})
        assert ws.receive_json()["event"] == "subscribed"
        # it writes after reading, while the server may write too: on SQLite, take the lock first
        with databases["one"].cursor(immediate=True) as cr:
            env = Environment(cr, SUPERUSER_ID)
            env["sys.session"].search([("user_id.login", "=", "demo")]).unlink()
        ws.send_json({"subscribe": ["broadcast"]})
        with pytest.raises(WebSocketDisconnect) as closed:
            while ws.receive_json()["event"] == "messages":  # other tests broadcast too
                pass
        assert closed.value.code == 4401
