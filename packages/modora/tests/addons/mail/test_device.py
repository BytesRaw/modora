# SPDX-License-Identifier: Apache-2.0
# pyright: reportOptionalMemberAccess=false
"""P21.6: news on the devices of a user: who is told, of what, when and in which words."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from modora.addons.mail.models import device as devices
from modora.exceptions import AccessError, ValidationError
from modora.orm import Command, Environment, fields
from modora.tests import assert_query_count, run_jobs
from modora.tools import webpush
from modora.tools.signatures import b64url_encode

KEYS = {
    "p256dh": "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
    "auth": "BTBZMqHH6r4Tts7J_aSIgg",
}


@pytest.fixture(scope="module")
def registry(install_modules):
    with install_modules("discuss", with_demo=True) as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.close()


@pytest.fixture
def people(env):
    group = env.ref("base.group_user").id
    return env["auth.user"].create(
        [{"name": name, "login": name.lower(), "email": f"{name.lower()}@example.com",
          "group_ids": [Command.link(group)]} for name in ("Ana", "Ben")]
    )  # fmt: skip


@pytest.fixture
def service(monkeypatch):
    """The push service: what it was given, and how it answers by address."""

    sent: list[tuple[str, dict]] = []
    answers: dict[str, Exception] = {}

    def send(subscription, message, **options):
        name = subscription.endpoint.rsplit("/", 1)[-1]
        if name in answers:
            raise answers[name]
        assert options["private"] and options["subject"]
        sent.append((name, json.loads(message)))

    monkeypatch.setattr(webpush, "send", send)
    return SimpleNamespace(sent=sent, answers=answers)


def signed_in(env, user):
    """A new session of the user: ``mail.device`` as called from its browser."""
    session, _token = env["sys.session"]._open(user.id)
    return env["mail.device"].with_user(user).with_context(session_id=session.id), session


def subscribe(env, user, name="phone"):
    model, session = signed_in(env, user)
    id_ = model.register(
        {"endpoint": f"https://fcm.googleapis.com/fcm/send/{name}", "keys": KEYS}, name
    )
    return env["mail.device"].browse(id_), session


def notify(env, user, author, kind="mention", **values):
    item = {"user_id": user.id, "kind": kind, "author_id": author.id, "body": "<p>the plan</p>",
            "summary": f"{author.name} mentioned you", "url": "/web/discuss/1", **values}  # fmt: skip
    return env["mail.inbox"]._notify([item])


def test_a_mention_reaches_the_device(env, people, service):
    ana, ben = people
    subscribe(env, ana)
    item = notify(env, ana, ben)
    assert service.sent == []  # a job sends it
    run_jobs(env)
    [(name, said)] = service.sent
    assert name == "phone" and said == {
        "title": "Ben mentioned you", "body": "the plan", "url": "/web/discuss/1",
        "tag": f"inbox-{item.id}", "unread": 1,
    }  # fmt: skip
    assert env["mail.device"].search([]).last_sent
    # a message on a record followed is for the inbox only
    notify(env, ana, ben, kind="message")
    run_jobs(env)
    assert len(service.sent) == 1


def test_choices_words_and_quiet_hours(env, people, service, monkeypatch):
    ana, ben = people
    subscribe(env, ana)
    prefs = env["auth.user"].with_user(ana)

    prefs.update_preferences({"push_text": "who"})
    notify(env, ana, ben, kind="assignment", summary="Ben: Call the bank")
    run_jobs(env)
    assert service.sent.pop()[1]["body"] == "Ben gave you an activity"
    prefs.update_preferences({"push_text": "none"})
    notify(env, ana, ben)
    run_jobs(env)
    _, said = service.sent.pop()
    assert "Ben" not in str(said) and said["title"] == "Modora"

    prefs.update_preferences({"push_text": "all", "push_off": ["mention"]})
    notify(env, ana, ben)
    run_jobs(env)
    assert service.sent == []
    notify(env, ana, ben, kind="activity", summary="Due: Call the bank")
    run_jobs(env)
    assert service.sent.pop()[1]["title"] == "Due: Call the bank"
    with pytest.raises(ValidationError):
        prefs.update_preferences({"push_off": ["nothing"]})

    # half past nine in the evening in Riyadh, quiet from eight to seven
    prefs.update_preferences({"push_off": [], "quiet_from": 20, "quiet_to": 7})
    ana.tz = "Asia/Riyadh"
    assert ana._is_quiet(datetime(2026, 12, 1, 18, 30))
    assert not ana._is_quiet(datetime(2026, 12, 1, 6, 0))
    monkeypatch.setattr(type(ana), "_is_quiet", lambda self, now=None: True)
    notify(env, ana, ben)
    run_jobs(env)
    assert service.sent == []
    assert env["mail.inbox"].with_user(ana).unread_count() == 5  # the inbox fills as usual


def test_who_is_using_modora_is_told_only_when_it_waits(env, people, service):
    ana, ben = people
    subscribe(env, ana)
    now = fields.Datetime.now()
    here = env["sys.presence"].create(
        {"user_id": ana.id, "state": "online", "seen": now, "used": now, "looking": True}
    )
    read, unread = notify(env, ana, ben), notify(env, ana, ben)
    run_jobs(env)
    assert service.sent == []
    read.with_user(ana).mark_read()
    run_jobs(env, now=now + timedelta(minutes=2))
    assert [said["tag"] for _name, said in service.sent] == [f"inbox-{unread.id}"]
    # a moment ago, but now in another window or with the page closed: told at once
    here.looking = False
    assert env["sys.presence"].who() == {str(ana.id): "online"}
    third = notify(env, ana, ben)
    run_jobs(env)
    assert service.sent[-1][1]["tag"] == f"inbox-{third.id}"


def test_signed_out_removed_and_dead_devices_get_nothing(env, people, service):
    ana, ben = people
    for name in ("signed-out", "removed", "dead", "expired", "good"):
        device, session = subscribe(env, ana, name)
        if name == "signed-out":
            session.unlink()
        elif name == "removed":
            device.with_user(ana).unlink()
        elif name == "expired":
            session.expires_at = fields.Datetime.now() - timedelta(seconds=1)
    service.answers["dead"] = webpush.Gone("410")
    notify(env, ana, ben)
    run_jobs(env)
    assert [name for name, _said in service.sent] == ["good"]
    assert env["mail.device"].search([("user_id", "=", ana.id)]).mapped("name") == ["expired", "good"]  # fmt: skip


def test_a_busy_service_is_asked_again(env, people, service):
    ana, ben = people
    subscribe(env, ana, "busy")
    subscribe(env, ana, "good")
    service.answers["busy"] = webpush.PushError("503", retry=True)
    notify(env, ana, ben)
    run_jobs(env)
    assert [name for name, _said in service.sent] == ["good"]
    del service.answers["busy"]
    run_jobs(env, now=fields.Datetime.now() + timedelta(minutes=5))
    assert [name for name, _said in service.sent] == ["good", "busy"]  # and nobody twice
    # not for ever
    service.answers["busy"] = webpush.PushError("503", retry=True)
    notify(env, ana, ben)
    run_jobs(env, now=fields.Datetime.now() + timedelta(days=30))
    assert not env["sys.job"].search([("model", "=", "mail.device"), ("state", "=", "pending")])


def test_registering(env, people):
    ana, ben = people
    device, session = subscribe(env, ana)
    model = env["mail.device"].with_user(ana).with_context(session_id=session.id)
    again = {"endpoint": "https://fcm.googleapis.com/fcm/send/phone", "keys": KEYS}
    assert model.register(again, "phone") == device.id
    # a browser that gives another address: the first is out of date
    other = model.register({**again, "endpoint": again["endpoint"] + "2"}, "phone")
    assert env["mail.device"].search([("user_id", "=", ana.id)]).ids == [other]
    # another user on the same browser takes it over
    taken, _session = subscribe(env, ben, "phone2")
    assert env["mail.device"].search([]).ids == [taken.id]
    loaded = env["mail.device"].with_user(ben).overview()
    assert loaded["devices"] == [{"id": taken.id, "name": "phone2", "here": False}]
    assert [kind["name"] for kind in loaded["kinds"]] == [
        "mention", "activity", "direct", "call",
    ]  # fmt: skip
    assert loaded["key"] == env["mail.device"].with_user(ana).overview()["key"]

    for wrong in (
        {**again, "endpoint": "https://10.0.0.1/x"}, {"endpoint": again["endpoint"]}, "x", {},
        {**again, "keys": {**KEYS, "p256dh": b64url_encode(b"\x04" + b"\x01" * 64)}},
        {**again, "keys": {"p256dh": 1, "auth": 2}},
    ):  # fmt: skip
        with pytest.raises(ValidationError):
            model.register(wrong)
    with pytest.raises(AccessError):  # an API key has no session
        env["mail.device"].with_user(ana).register(again)


def test_push_services_learn_who_sends(env, people, monkeypatch):
    """Apple's refuses every message of ``@localhost``, so a server without a web address in its
    settings goes by the address its first device was added at."""
    (device, _session), config = signed_in(env, people[0]), env["sys.config"]
    at = "http://localhost:8069"
    monkeypatch.setattr(type(env["auth.user"]), "_base_url", lambda self: at)
    subscription = {"endpoint": "https://web.push.apple.com/a", "keys": KEYS}
    device.register(subscription)
    assert not config.get_param(devices.ADDRESS_PARAM)
    at = "http://erp.example.com"  # behind a proxy that does not say https
    device.register(subscription)
    assert env["mail.device"]._subject() == "https://erp.example.com"
    at = "https://other.example.com"
    device.register(subscription)
    assert env["mail.device"]._subject() == "https://erp.example.com"
    config.set_param("web.base_url", "https://www.example.com/")
    assert env["mail.device"]._subject() == "https://www.example.com"


def test_devices_are_private(env, people):
    ana, ben = people
    device, _session = subscribe(env, ana)
    theirs = device.with_user(ben)
    with pytest.raises(AccessError):
        theirs.unlink()
    assert not env["mail.device"].with_user(ben).search([])
    with pytest.raises(AccessError):
        device.with_user(ana).write({"name": "x"})
    assert "endpoint" not in device.with_user(ana).read()[0]
    env["mail.device"].with_user(ben).unregister("https://fcm.googleapis.com/fcm/send/phone")
    assert device.exists()
    env["mail.device"].with_user(ana).unregister("https://fcm.googleapis.com/fcm/send/phone")
    assert not device.exists()


def test_a_user_has_so_many_devices(env, people, monkeypatch):
    ana, _ben = people
    monkeypatch.setattr(devices, "MAX_DEVICES", 2)
    for name in ("a", "b", "c"):
        subscribe(env, ana, name)
    assert env["mail.device"].search([]).mapped("name") == ["b", "c"]


def test_direct_messages(env, people, service):
    ana, ben = people
    subscribe(env, ana)
    subscribe(env, ben, "ben")
    rooms = env["discuss.room"].with_user(ben)
    direct = rooms.browse(rooms.open_direct([ana.id]))
    message = direct.post("Lunch at **one**?")
    run_jobs(env)
    [(name, said)] = service.sent
    assert name == "phone" and said["title"] == "Ben" and "Lunch" in said["body"]
    assert said["url"] == f"/web/discuss/{direct.id}?message={message['id']}"
    assert said["tag"] == f"discuss-{message['id']}"

    # read before the job ran, or not wanted: nothing
    service.sent.clear()
    late = direct.post("Never mind")
    direct.with_user(ana).mark_read(late["id"])
    run_jobs(env)
    member = env["discuss.member"].search([("room_id", "=", direct.id), ("user_id", "=", ana.id)])
    member.notify = "none"
    direct.post("Hello?")
    direct.post("@Ana hello?", mention_ids=[ana.id])
    run_jobs(env)
    assert service.sent == []
    # a room is not a direct chat: only mentions are told
    room = rooms.browse(rooms.create_room("Plans", "private", user_ids=[ana.id]))
    room.post("Anybody?")
    room.post("@Ana?", mention_ids=[ana.id])
    run_jobs(env)
    assert [said["title"] for _name, said in service.sent] == ["Ben mentioned you in Plans"]


def test_nobody_with_a_device_costs_one_query(env, people):
    ana, ben = people
    item = notify(env, ana, ben)
    env.flush_all()
    with assert_query_count(env, 1):
        env["mail.device"]._tell(item, [ana.id, ben.id])


def test_many_people_take_as_many_queries_as_few(env, service):
    def told(count):
        group = env.ref("base.group_user").id
        users = env["auth.user"].create(
            [{"name": f"P{count}-{i}", "login": f"p{count}-{i}", "group_ids": [Command.link(group)]}
             for i in range(count)]
        )  # fmt: skip
        for user in users:
            subscribe(env, user, f"d{count}-{user.id}")
        items = env["mail.inbox"]._notify(
            {"user_id": user.id, "kind": "mention", "summary": "Hello", "url": "/web"}
            for user in users
        )
        env.flush_all()
        env.invalidate_all()
        before = env.cr.query_count
        assert items._push(users.ids) == count
        env.flush_all()
        return env.cr.query_count - before

    told(1)
    assert told(3) == told(12)
