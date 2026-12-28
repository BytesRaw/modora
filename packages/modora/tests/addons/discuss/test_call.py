# SPDX-License-Identifier: Apache-2.0
# pyright: reportOptionalMemberAccess=false
"""P23: calls in rooms: who may join, ringing and what is missed, the messages between browsers
and that they are gone afterwards, and the relay."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import threading
from datetime import timedelta

import pytest

from modora.addons.discuss.models import call as calls
from modora.addons.discuss.models.call import call_channel, duration, relay_credential, server_list
from modora.db.errors import is_retryable
from modora.exceptions import AccessError, UserError, ValidationError
from modora.orm import Command, Environment, fields
from modora.tests import run_jobs
from modora.tools import webpush

KEYS = {
    "p256dh": "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
    "auth": "BTBZMqHH6r4Tts7J_aSIgg",
}


@pytest.fixture(scope="module")
def registry(install_modules):
    with install_modules("discuss") as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.close()


def make_people(env, names=("Ana", "Ben", "Cleo", "Dora", "Emil", "Fay")):
    group = env.ref("base.group_user").id
    return env["auth.user"].create(
        [{"name": name, "login": name.lower(), "email": f"{name.lower()}@example.com",
          "group_ids": [Command.link(group)]} for name in names]
    )  # fmt: skip


@pytest.fixture
def people(env):
    return make_people(env)


def rooms(env, user):
    return env["discuss.room"].with_user(user).with_context(lang="en_US")


def key(user, page=1):
    return f"page-{page}-of-{user.login}-0123456789"


def direct(env, *users):
    return env["discuss.room"].browse(rooms(env, users[0]).open_direct([u.id for u in users[1:]]))


def join(room, user, page=1, **options):
    return room.with_user(user).join_call(key(user, page), **options)


def of(env, user, said):
    return env["discuss.call"].with_user(user).browse(said["call"]["id"])


def states(said):
    call = said.get("call", said)
    return {person["name"]: person["state"] for person in call["people"]}


def sent(env, channel):
    return [
        (m["message"]["type"], m["message"]["payload"])
        for m in env.cr.precommit.data.get("sys.bus", [])
        if m["channel"] == channel
    ]


def told(env, room):
    """The call as the room was told last."""
    return [
        payload
        for type_, payload in sent(env, f"discuss.room:{room.id}")
        if type_ == "discuss.call/changed"
    ][-1]


def last_line(env, room):
    return env["discuss.message"].search([("room_id", "=", room.id)], order="id desc", limit=1)


# ---------------------------------------------------------------- one to one
def test_a_call_rings_is_answered_and_leaves_its_length(env, people):
    ana, ben, *_ = people
    room = direct(env, ana, ben)
    begun = join(room, ana, video=True)
    assert (begun["call"]["state"], begun["call"]["video"], begun["seat"]) == ("ringing", True, 1)
    assert states(begun) == {"Ana": "joined", "Ben": "ringing"}
    [ringing] = [p for p in begun["call"]["people"] if p["name"] == "Ben"]
    assert 40 <= ringing["left"] <= 45 and ringing["by"] == "Ana"
    [seen] = [r for r in rooms(env, ben).overview() if r["id"] == room.id]
    assert states(seen["call"]) == states(begun)  # a page opened now rings too

    answered = join(room, ben)
    assert (answered["call"]["id"], answered["seat"]) == (begun["call"]["id"], 2)
    assert (told(env, room)["state"], states(told(env, room))) == (
        "open", {"Ana": "joined", "Ben": "joined"},
    )  # fmt: skip
    call = env["discuss.call"].browse(begun["call"]["id"])
    call.answered_date -= timedelta(minutes=12, seconds=5)
    of(env, ana, begun).leave(key(ana))  # one alone is no call
    assert (call.state, told(env, room)["state"]) == ("ended", "ended")
    assert {p.state for p in call.person_ids} == {"left"}
    line = last_line(env, room)
    assert (line.text, line.author_id, line.call_id) == ("Call, 12 minutes", ana, call)
    payload = line._payload()[0]["call"]
    assert 725 <= payload.pop("seconds") <= 735
    assert payload == {"state": "ended", "video": True, "people": [ana.id, ben.id]}
    for user in (ana, ben):  # who was there has nothing to read
        [row] = [r for r in rooms(env, user).overview() if r["id"] == room.id]
        assert (row["unread"], row["call"]) == (0, None)
    assert env["mail.inbox"].search_count([("kind", "=", "call")]) == 0
    assert of(env, ana, begun).leave(key(ana)) is True  # twice does no harm


def test_what_nobody_answers_is_missed(env, people):
    ana, ben, *_ = people
    room = direct(env, ana, ben)
    begun = join(room, ana)
    of(env, ana, begun).leave(key(ana))
    assert env["discuss.call"].browse(begun["call"]["id"]).state == "missed"
    assert last_line(env, room).text == "Missed call"
    [item] = env["mail.inbox"].search([("user_id", "=", ben.id)])
    assert (item.kind, item.summary) == ("call", "Missed call from Ana")
    assert item.url == f"/web/discuss/{room.id}"
    [row] = [r for r in rooms(env, ben).overview() if r["id"] == room.id]
    assert row["unread"] == 1
    # reading the chat settles it
    room.with_user(ben).mark_read(last_line(env, room).id)
    assert item.is_read


def test_ringing_stops_by_itself_also_when_the_caller_vanished(env, people):
    ana, ben, *_ = people
    room = direct(env, ana, ben)
    begun = join(room, ana)
    call = env["discuss.call"].browse(begun["call"]["id"])
    run_jobs(env)
    assert call.state == "ringing"
    # their browser crashed: the job ends it
    call.person_ids.write({"rung_date": fields.Datetime.now() - timedelta(minutes=2)})
    call.person_ids.write({"seen_date": fields.Datetime.now() - timedelta(minutes=2)})
    run_jobs(env, now=fields.Datetime.now() + timedelta(seconds=55))
    assert call.state == "missed"
    assert env["mail.inbox"].search_count([("user_id", "=", ben.id), ("kind", "=", "call")]) == 1


def test_who_declines_has_missed_nothing(env, people):
    ana, ben, *_ = people
    room = direct(env, ana, ben)
    begun = join(room, ana)
    of(env, ben, begun).decline()
    assert (told(env, room)["state"], states(told(env, room))["Ben"]) == ("missed", "declined")
    assert env["mail.inbox"].search_count([("user_id", "=", ben.id)]) == 0


def test_two_who_call_each_other_are_in_one_call(env, people):
    ana, ben, *_ = people
    room = direct(env, ana, ben)
    first, second = join(room, ana), join(room, ben)
    assert first["call"]["id"] == second["call"]["id"]
    assert second["call"]["state"] == "open"


def test_two_calls_at_the_same_moment_are_one(registry):
    """Both begin one before either has committed: the second is run again, and joins."""
    if registry.database.dialect != "postgresql":
        pytest.skip("one writer at a time")
    with registry.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        users = make_people(env, ("Gus", "Hal")).ids
        room_id = rooms(env, env["auth.user"].browse(users[0])).open_direct([users[1]])
    ready = threading.Barrier(2)
    found, retried = {}, []

    def call(uid):
        for attempt in range(5):
            try:
                with registry.cursor() as cr:
                    env = Environment(cr, uid, {})
                    user = env["auth.user"].sudo().browse(uid)
                    room = env["discuss.room"].browse(room_id)
                    assert room.sudo().member_ids  # both look before either writes
                    if not attempt:
                        ready.wait(10)
                    said = room.join_call(key(user))
                found[uid] = said["call"]["id"]
                return
            except Exception as exc:
                if not is_retryable(exc):
                    raise
                retried.append(uid)

    threads = [threading.Thread(target=call, args=(uid,)) for uid in users]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert len(set(found.values())) == 1 and set(found) == set(users) and retried
    with registry.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        [call_] = env["discuss.call"].search([("room_id", "=", room_id)])
        assert call_.state == "open" and len(call_.person_ids) == 2
        env["auth.user"].browse(users).write({"active": False})


# ---------------------------------------------------------------- who may
def test_only_members_join_or_see_a_call(env, people):
    ana, ben, cleo, *_ = people
    room = direct(env, ana, ben)
    begun = join(room, ana)
    call = of(env, cleo, begun)
    with pytest.raises(AccessError):
        join(room, cleo)
    for attempt in (
        lambda: call.stay(key(ana)),
        lambda: call.signal(key(ana), ben.id, 1, {}),
        lambda: call.ring(key(ana), [cleo.id]),
        lambda: call.share(key(ana), True),
        lambda: call.read(["state"]),
    ):
        with pytest.raises(AccessError):
            attempt()
    call.decline()
    call.leave(key(ana))
    assert env["discuss.call"].browse(call.id).state == "ringing"  # nothing happened
    assert not env["discuss.call"].with_user(cleo).search([])
    assert not env["discuss.call.person"].with_user(cleo).search([])
    assert not env["discuss.call"].with_user(env.ref("base.user_admin")).search([])
    assert env["discuss.call"].with_user(ben).search([]).ids == [call.id]
    with pytest.raises(AccessError):
        env["discuss.call"].with_user(ana).browse(call.id).write({"state": "ended"})
    # and the page's key is nobody's business
    with pytest.raises(AccessError):
        env["discuss.call.person"].with_user(ana).search([]).read(["key"])
    outside = env["auth.user"].create({"name": "Outside", "login": "outside"})
    with pytest.raises(AccessError):
        env["discuss.call"].with_user(outside).network()


def test_who_leaves_the_room_leaves_its_call(env, people):
    ana, ben, *_ = people
    room = env["discuss.room"].browse(rooms(env, ana).create_room("Plans", user_ids=[ben.id]))
    begun = join(room, ana)
    join(room, ben)
    room.with_user(ana).remove_member(ben.id)
    assert states(told(env, room)) == {"Ana": "joined", "Ben": "left"}
    with pytest.raises(AccessError):
        of(env, ben, begun).stay(key(ben))
    room.with_user(ana).archive_room()
    assert env["discuss.call"].browse(begun["call"]["id"]).state == "ended"


def test_alone_or_with_a_made_up_key_there_is_no_call(env, people):
    ana, ben, *_ = people
    notes = env["discuss.room"].browse(rooms(env, ana).open_direct([]))
    with pytest.raises(UserError):
        join(notes, ana)
    with pytest.raises(UserError):
        direct(env, ana, ben).with_user(ana).join_call("x:1")


# ---------------------------------------------------------------- groups
def test_a_room_does_not_ring_and_holds_four(env, people):
    ana, *others = people
    room = env["discuss.room"].browse(
        rooms(env, ana).create_room("Plans", user_ids=[u.id for u in others])
    )
    begun = join(room, ana)
    assert (begun["call"]["state"], begun["call"]["waits"]) == ("open", True)
    assert states(begun) == {"Ana": "joined"}
    for seat, user in enumerate(others[:3], 2):
        assert join(room, user)["seat"] == seat
    with pytest.raises(UserError, match="full"):
        join(room, others[3])
    of(env, others[0], begun).leave(key(others[0]))
    assert join(room, others[3])["call"]["state"] == "open"
    # everybody but one leaves: it goes on, and ends with the last
    call = env["discuss.call"].browse(begun["call"]["id"])
    for user in (ana, others[1], others[2]):
        of(env, user, begun).leave(key(user))
    assert call.state == "open"
    of(env, others[3], begun).leave(key(others[3]))
    assert call.state == "ended"
    assert last_line(env, room).text.startswith("Call, ")


def test_waiting_alone_in_a_room_leaves_no_line(env, people):
    ana, ben, *_ = people
    room = env["discuss.room"].browse(rooms(env, ana).create_room("Plans", user_ids=[ben.id]))
    begun = join(room, ana)
    of(env, ana, begun).leave(key(ana))
    assert env["discuss.call"].browse(begun["call"]["id"]).state == "ended"
    assert not last_line(env, room)


def test_a_direct_chat_of_three_and_calling_somebody_in(env, people):
    ana, ben, cleo, dora, *_ = people
    room = direct(env, ana, ben, cleo)
    begun = join(room, ana)
    assert states(begun) == {"Ana": "joined", "Ben": "ringing", "Cleo": "ringing"}
    join(room, ben)
    call = env["discuss.call"].browse(begun["call"]["id"])
    call.person_ids.filtered(lambda p: p.user_id == cleo).rung_date -= timedelta(minutes=1)
    after = of(env, ana, begun).stay(key(ana))
    assert (after["state"], states(after)["Cleo"]) == ("open", "missed")
    of(env, ben, begun).ring(key(ben), [cleo.id, dora.id, ana.id])  # only who is in the chat
    assert states(told(env, room)) == {"Ana": "joined", "Ben": "joined", "Cleo": "ringing"}
    [again] = [p for p in told(env, room)["people"] if p["name"] == "Cleo"]
    assert again["by"] == "Ben"


def test_a_meeting_does_not_ring(env, people):
    ana, ben, *_ = people
    room = direct(env, ana, ben)
    begun = join(room, ana, ring=False)
    assert (begun["call"]["state"], states(begun)) == ("open", {"Ana": "joined"})
    assert join(room, ben)["call"]["id"] == begun["call"]["id"]


# ---------------------------------------------------------------- pages
def test_another_device_takes_the_call_over(env, people):
    ana, ben, *_ = people
    room = direct(env, ana, ben)
    begun = join(room, ana)
    join(room, ben)
    assert join(room, ben, page=2)["seat"] == 3
    assert sent(env, call_channel(ben.id, key(ben))) == [
        ("discuss.call/moved", {"id": begun["call"]["id"]})
    ]
    with pytest.raises(AccessError):
        of(env, ben, begun).stay(key(ben))
    of(env, ben, begun).leave(key(ben))  # the old page closes: the call goes on
    assert states(of(env, ben, begun).stay(key(ben, 2)))["Ben"] == "joined"


def test_a_silent_page_is_out_and_a_heard_one_stays(env, people):
    ana, ben, *_ = people
    room = direct(env, ana, ben)
    begun = join(room, ana)
    join(room, ben)
    call = env["discuss.call"].browse(begun["call"]["id"])
    gone = call.person_ids.filtered(lambda p: p.user_id == ben)
    gone.seen_date -= timedelta(seconds=30)
    assert of(env, ana, begun).stay(key(ana))["state"] == "open"
    gone.seen_date -= timedelta(seconds=30)
    assert of(env, ana, begun).stay(key(ana))["state"] == "ended"


def test_a_call_everybody_vanished_from_is_not_shown(env, people):
    ana, ben, *_ = people
    room = direct(env, ana, ben)
    begun = join(room, ana)
    call = env["discuss.call"].browse(begun["call"]["id"])
    call.person_ids.write({"seen_date": fields.Datetime.now() - timedelta(minutes=5)})
    [row] = [r for r in rooms(env, ben).overview() if r["id"] == room.id]
    assert row["call"] is None
    call.person_ids.write({"rung_date": fields.Datetime.now() - timedelta(minutes=5)})
    assert join(room, ben)["call"]["id"] != call.id  # and does not stand in the way
    assert call.state == "missed"


def test_sharing_is_for_one_at_a_time(env, people):
    ana, ben, *_ = people
    room = direct(env, ana, ben)
    begun = join(room, ana)
    join(room, ben)
    of(env, ana, begun).share(key(ana), True)
    assert told(env, room)["sharing"] == ana.id
    with pytest.raises(UserError, match="Ana is sharing"):
        of(env, ben, begun).share(key(ben), True)
    of(env, ben, begun).share(key(ben), False)  # not theirs to stop
    assert told(env, room)["sharing"] == ana.id
    of(env, ana, begun).share(key(ana), False)
    of(env, ben, begun).share(key(ben), True)
    assert told(env, room)["sharing"] == ben.id


# ---------------------------------------------------------------- between browsers
def test_addresses_reach_one_page_and_are_deleted_with_the_call(env, people):
    ana, ben, cleo, *_ = people
    room = direct(env, ana, ben, cleo)
    begun = join(room, ana)
    join(room, ben)
    bus = env["sys.bus"]
    mine = call_channel(ben.id, key(ben))
    assert bus.with_user(ben)._check_channels([mine, f"{mine}:x", "discuss.call:"]) == [mine]
    assert bus.with_user(ana)._check_channels([mine]) == []
    offer = {"type": "offer", "sdp": "v=0 192.0.2.7"}
    assert of(env, ana, begun).signal(key(ana), ben.id, 2, offer)
    assert sent(env, mine) == [
        ("discuss.call/signal", {"id": begun["call"]["id"], "from": ana.id, "seat": 1, "data": offer})
    ]  # fmt: skip
    assert not of(env, ana, begun).signal(key(ana), ben.id, 1, offer)  # an earlier page of Ben
    assert not of(env, ana, begun).signal(key(ana), cleo.id, 2, offer)  # not in the call
    with pytest.raises(UserError):
        of(env, ana, begun).signal(key(ana), ben.id, 2, {"sdp": "x" * 70_000})
    env.cr.precommit.run()
    table = bus._sa_table

    def stored():
        rows = env.cr.execute(table.select().where(table.c.channel.like("discuss.call:%"))).all()
        return [row.message for row in rows]

    assert "192.0.2.7" in json.dumps(stored())
    last = bus._last_id()
    of(env, ana, begun).leave(key(ana))
    of(env, ben, begun).leave(key(ben))
    forgotten = {"type": "discuss.call/forgotten", "payload": None}
    assert stored() and all(message == forgotten for message in stored())
    # a number is not given twice: pages would take the news for something they saw
    env.cr.precommit.run()
    news = env.cr.execute(table.select().where(table.c.channel == f"discuss.room:{room.id}")).all()
    states = [row.message["payload"].get("state") for row in news if row.id > last]
    assert states[-1] == "ended"
    # one that was on its way when the call ended goes with the last look
    env.cr.execute(table.insert().values(channel=mine, message=offer, date=fields.Datetime.now()))
    run_jobs(env, now=fields.Datetime.now() + timedelta(minutes=2))
    assert all(message == forgotten for message in stored())
    assert not env["discuss.call"].browse(begun["call"]["id"]).person_ids.filtered("key")


def test_the_relay_gets_a_password_that_ends(env, people):
    ana, *_ = people
    network = env["discuss.call"].with_user(ana).network
    assert network() == {"servers": [], "relay": False, "relay_only": False, "limit": calls.LIMIT}
    settings = env["sys.settings"]
    values = {
        "discuss_relay_servers": "stun:stun.example.com, turn:relay.example.com:3478?transport=udp "
        "turns:[2001:db8::1]:443",
        "discuss_relay_secret": "north", "discuss_relay_only": True,
    }  # fmt: skip
    settings.create(values).execute()
    said = network()
    assert said["relay"] and said["relay_only"]
    stun, turn = said["servers"]
    assert stun == {"urls": ["stun:stun.example.com"]}
    assert len(turn["urls"]) == 2
    _until, uid = turn["username"].split(":")
    assert int(uid) == ana.id
    digest = hmac.new(b"north", turn["username"].encode(), hashlib.sha1).digest()
    assert turn["credential"] == base64.b64encode(digest).decode()
    assert relay_credential("s", 7, now=1000)[0] == f"{1000 + calls.CREDENTIAL_TTL}:7"
    settings.create({**values, "discuss_relay_user": "rented"}).execute()
    assert network()["servers"][1]["username"] == "rented"
    assert network()["servers"][1]["credential"] == "north"
    for bad in ("relay.example.com", "turn:relay.example.com;x", "stun:a.example?transport=udp"):
        with pytest.raises(ValidationError):
            settings.create({"discuss_relay_servers": bad})
    with pytest.raises(ValidationError):
        settings.create({"discuss_relay_servers": "stun:a.example", "discuss_relay_only": True})


def test_server_lists_and_lengths():
    assert server_list(" turn:a.example:3478,\nstun:b.example ") == ["turn:a.example:3478", "stun:b.example"]  # fmt: skip
    assert server_list(None) == []
    assert [duration(s) for s in (1, 40, 60, 750, 3900)] == [
        "1 second", "40 seconds", "1 minute", "12 minutes", "1 h 05 min",
    ]  # fmt: skip


# ---------------------------------------------------------------- devices
@pytest.fixture
def pushed(monkeypatch):
    """What devices were told: ``[(device, message, options)]``."""
    found = []

    def send(subscription, message, **options):
        found.append((subscription.endpoint.rsplit("/", 1)[-1], json.loads(message), options))

    monkeypatch.setattr(webpush, "send", send)
    return found


def phone(env, user):
    session, _token = env["sys.session"]._open(user.id)
    env["mail.device"].with_user(user).with_context(session_id=session.id).register(
        {"endpoint": f"https://fcm.googleapis.com/fcm/send/{user.login}", "keys": KEYS}, "phone"
    )


def test_devices_ring_and_stop(env, people, pushed):
    ana, ben, *_ = people
    phone(env, ben)
    room = direct(env, ana, ben)
    begun = join(room, ana)
    run_jobs(env)
    [(device, said, options)] = pushed
    assert (device, said["title"], said["body"]) == ("ben", "Ana", "is calling you")
    assert said["ring"] is True and options["ttl"] <= 45
    assert said["url"] == f"/web/discuss/{room.id}?call=1"
    pushed.clear()
    join(room, ben)  # answered at the computer: the phone stops
    run_jobs(env)
    [(_, over, _)] = pushed
    assert (over["tag"], over["over"]) == (said["tag"], True)
    pushed.clear()
    of(env, ana, begun).leave(key(ana))
    begun = join(room, ana)
    run_jobs(env)
    of(env, ana, begun).leave(key(ana))
    run_jobs(env)
    assert [m["title"] for _, m, _ in pushed] == ["Ana", "Missed call from Ana"]
    assert "over" not in pushed[1][1]


def test_ringing_respects_muted_chats_quiet_hours_and_choices(env, people, pushed):
    ana, ben, *_ = people
    phone(env, ben)
    room = direct(env, ana, ben)

    def ring():
        pushed.clear()
        begun = join(room, ana)
        run_jobs(env)
        of(env, ana, begun).leave(key(ana))
        run_jobs(env)
        return [m["title"] for _, m, _ in pushed]

    ben.write({"push_text": "none"})
    assert ring() == ["Modora", "Modora"]
    assert pushed[0][1]["body"] == "Somebody is calling you."
    now = fields.Datetime.now().hour
    ben.write({"tz": "UTC", "quiet_from": now, "quiet_to": (now + 2) % 24})
    before = env["mail.inbox"].search_count([("user_id", "=", ben.id)])
    assert ring() == []
    assert env["mail.inbox"].search_count([("user_id", "=", ben.id)]) == before + 1
    ben.write({"quiet_from": 0, "quiet_to": 0, "push_off": ["call"]})
    assert ring() == []
    ben.write({"push_off": []})
    room.with_user(ben).set_choices(muted=True)
    before = env["mail.inbox"].search_count([("user_id", "=", ben.id)])
    assert ring() == []
    assert env["mail.inbox"].search_count([("user_id", "=", ben.id)]) == before


# ---------------------------------------------------------------- keeping
def test_old_calls_go_with_the_messages(env, people):
    ana, ben, *_ = people
    room = direct(env, ana, ben)
    begun = join(room, ana)
    of(env, ana, begun).leave(key(ana))
    call = env["discuss.call"].browse(begun["call"]["id"])
    call.end_date -= timedelta(days=40)
    env["discuss.message"]._gc()
    assert call.exists()
    env["sys.config"].set_param("discuss.keep_direct_days", "30")
    env["discuss.message"]._gc()
    assert not call.exists()


def test_the_queries_of_the_overview_do_not_grow_with_calls(env, people):
    ana, *others = people

    def measured():
        env.flush_all()
        env.invalidate_all()
        before = env.cr.query_count
        rooms(env, ana).overview()
        return env.cr.query_count - before

    join(direct(env, ana, others[0]), others[0])
    one = measured()
    for user in others[1:]:
        join(direct(env, ana, user), user)
    assert measured() == one


# ---------------------------------------------------------------- contacts
def test_contacts_who_are_users_can_be_called(env, people):
    ana, ben, _cleo = people[0], people[1], people[2]
    people._contacts()
    client = env["contact.contact"].create({"name": "Client"})
    contacts = (ana.contact_id | ben.contact_id | client).with_user(ana)
    assert contacts.mapped("can_call") == [False, True, False]  # not oneself
    opened = ben.contact_id.with_user(ana).action_call()
    room = env["discuss.room"].with_user(ana).open_direct([ben.id])
    assert opened == {"type": "url", "url": f"/web/discuss/{room}?call=1", "target": "self"}
    with pytest.raises(UserError, match="only users"):
        client.with_user(ana).action_call()
