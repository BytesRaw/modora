# SPDX-License-Identifier: Apache-2.0
# pyright: reportOptionalMemberAccess=false
"""P17: rooms, membership, posting, reading, mentions, records in messages and retention."""

from __future__ import annotations

import threading
from datetime import timedelta

import pytest

from modora.addons.base.models.sys_privacy import erase_personal_data, personal_data
from modora.addons.discuss.text import links, to_html
from modora.exceptions import AccessError, UserError
from modora.orm import Command, Environment, fields
from modora.tests import assert_query_count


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
          "group_ids": [Command.link(group)]} for name in ("Ana", "Ben", "Cleo", "Dora")]
    )  # fmt: skip


def rooms(env, user):
    return env["discuss.room"].with_user(user).with_context(lang="en_US")


def messages(env, user, *ids):
    return env["discuss.message"].with_user(user).browse(ids)


@pytest.fixture
def room(env, people):
    """A private room of Ana (its owner) and Ben."""
    ana, ben, *_ = people
    return env["discuss.room"].browse(
        rooms(env, ana).create_room("Plans", "private", user_ids=[ben.id])
    )


def as_(room, user):
    return room.with_user(user)


def sent(env, channel):
    """The bus messages of this transaction on a channel, as (type, payload)."""
    return [
        (m["message"]["type"], m["message"]["payload"])
        for m in env.cr.precommit.data.get("sys.bus", [])
        if m["channel"] == channel
    ]


# ---------------------------------------------------------------- text
@pytest.mark.parametrize(
    ("text", "html"),
    [
        ("one\ntwo\n\nthree", "<p>one<br>two</p><p>three</p>"),
        ("<script>x</script>", "<p>&lt;script&gt;x&lt;/script&gt;</p>"),
        ("**bold** *it* ~~no~~ `a*b*`", "<p><strong>bold</strong> <em>it</em> <s>no</s> <code>a*b*</code></p>"),
        ("2*3*4 snake_case", "<p>2*3*4 snake_case</p>"),
        ("- a\n- b", "<ul><li>a</li><li>b</li></ul>"),
        ("> said\nanswer", "<blockquote>said</blockquote><p>answer</p>"),
        ("```\n<b>\n```", "<pre><code>&lt;b&gt;</code></pre>"),
    ],
)  # fmt: skip
def test_marks_become_html_and_the_rest_is_escaped(text, html):
    assert to_html(text) == html


def test_links_leave_out_the_punctuation_and_cannot_leave_their_attribute():
    text = 'See https://a.example/x_(y)?q="1", or (/web/contacts/7).'
    assert links(text) == ["https://a.example/x_(y)?q=", "/web/contacts/7"]
    assert 'href="https://a.example/&quot;' not in to_html('https://a.example/"onclick="x')
    assert links("`https://code.example`") == []


def test_mentions_are_marked_with_the_longest_name():
    html = to_html("@Ana Ruiz and @Ana, not x@Ana.com, @all", {1: "Ana", 2: "Ana Ruiz"}, True)
    assert 'data-user="2">@Ana Ruiz</span>' in html
    assert 'data-user="1">@Ana</span>,' in html
    assert html.count("md-mention-name") == 3


# ---------------------------------------------------------------- rooms and rights
def test_only_members_read_a_room_administrators_included(env, people, room):
    ana, ben, cleo, _ = people
    said = as_(room, ana).post("Secret plan")
    admin = env.ref("base.user_admin")
    for user in (cleo, admin):
        with pytest.raises(AccessError):
            as_(room, user).history()
        with pytest.raises(AccessError):
            as_(room, user).post("Hello")
        with pytest.raises(AccessError):
            messages(env, user, said["id"]).react("👍")
        with pytest.raises(AccessError):
            messages(env, user, said["id"]).edit("x")
        assert not env["discuss.message"].with_user(user).search([("room_id", "=", room.id)])
        assert not env["discuss.member"].with_user(user).search([("room_id", "=", room.id)])
        assert rooms(env, user).find_messages("secret") == []
        assert room.id not in [r["id"] for r in rooms(env, user).overview()]
        assert env["sys.bus"].with_user(user)._check_channels([f"discuss.room:{room.id}"]) == []
    assert [m["text"] for m in as_(room, ben).history()["messages"]] == ["Secret plan"]
    assert env["sys.bus"].with_user(ben)._check_channels([f"discuss.room:{room.id}"])


def test_nothing_is_written_around_the_methods(env, people, room):
    ana = people[0]
    said = as_(room, ana).post("Hi")
    with pytest.raises(AccessError):
        env["discuss.message"].with_user(ana).create({"room_id": room.id, "text": "x"})
    with pytest.raises(AccessError):
        messages(env, ana, said["id"]).write({"author_id": people[1].id})
    with pytest.raises(AccessError):
        env["discuss.member"].with_user(ana).create({"room_id": room.id, "user_id": people[2].id})


def test_open_rooms_follow_company_and_groups(env, people):
    ana, ben, *_ = people
    other = env["org.company"].create({"name": "Elsewhere"})
    group = env["auth.group"].create({"name": "Cooks"})
    ben.write({"company_ids": [Command.link(other.id)]})
    model = env["discuss.room"]
    model.create({"name": "Theirs", "kind": "open", "company_id": other.id})
    model.create({"name": "Kitchen", "kind": "open", "group_ids": [Command.link(group.id)]})
    model.create({"name": "Hidden", "kind": "private"})

    def names(user):
        return {r["name"] for r in rooms(env, user).browse_rooms()}

    assert names(ana) == {"General"}
    assert names(ben) == {"General", "Theirs"}
    ana.write({"group_ids": [Command.link(group.id)]})
    assert names(ana) == {"General", "Kitchen"}
    kitchen = model.search([("name", "=", "Kitchen")])
    with pytest.raises(AccessError):
        as_(kitchen, ben).join()
    as_(kitchen, ana).join()
    assert "Kitchen" not in names(ana)
    assert "Kitchen" in {r["name"] for r in rooms(env, ana).overview()}


def test_a_direct_chat_is_the_same_whoever_opens_it(env, people):
    ana, ben, cleo, _ = people
    first = rooms(env, ana).open_direct([ben.id])
    assert rooms(env, ben).open_direct([ana.id]) == first
    assert rooms(env, ana).open_direct([ben.id, cleo.id]) != first
    alone = rooms(env, ana).open_direct([])
    assert rooms(env, ana).open_direct([ana.id]) == alone
    [mine] = [r for r in rooms(env, ana).overview() if r["id"] == first]
    [his] = [r for r in rooms(env, ben).overview() if r["id"] == first]
    assert (mine["name"], his["name"]) == ("Ben", "Ana")
    with pytest.raises(UserError):
        as_(env["discuss.room"].browse(first), ana).leave()
    portal = env["auth.user"].create({"name": "Outside", "login": "outside"})
    with pytest.raises(UserError):
        rooms(env, ana).open_direct([portal.id])


def test_owners_run_a_room_and_someone_removed_hears_no_more(env, people, room):
    ana, ben, cleo, dora = people
    assert as_(room, ben).add_members([cleo.id, ana.id]) == [cleo.id]
    with pytest.raises(AccessError):
        as_(room, ben).remove_member(cleo.id)
    with pytest.raises(AccessError):
        as_(room, ben).change_room({"name": "Mine"})
    as_(room, ana).post("hello", mention_ids=[cleo.id])
    as_(room, ana).remove_member(cleo.id)
    revoked = sent(env, "sys.bus/revoke")
    assert revoked and revoked[-1][1] == {"uids": [cleo.id], "channel": f"discuss.room:{room.id}"}
    assert ("discuss.room/left", {"room_id": room.id}) in sent(env, f"user:{cleo.id}")
    assert env["mail.inbox"].with_user(cleo).unread_count() == 0
    as_(room, ana).change_room({"name": "Plans 2", "description": "For next year"})
    assert room.name == "Plans 2"
    with pytest.raises(UserError):
        as_(room, ana).change_room({"direct_key": "1"})
    as_(room, ana).leave()  # the last owner: the members run it from now on
    as_(room, ben).add_members([dora.id])
    as_(room, ben).set_role(dora.id, "owner")
    with pytest.raises(AccessError):
        as_(room, ben).archive_room()
    as_(room, dora).archive_room()
    assert room.id not in [r["id"] for r in rooms(env, ben).overview()]
    with pytest.raises(UserError):
        as_(room, ben).post("anyone?")


# ---------------------------------------------------------------- posting
def test_posting_numbers_unread_messages_and_reading_clears_them(env, people, room):
    ana, ben, *_ = people

    def mine(user):
        return next(r for r in rooms(env, user).overview() if r["id"] == room.id)

    first = as_(room, ana).post("one")
    last = as_(room, ana).post("two")
    assert mine(ana)["unread"] == 0
    assert (mine(ben)["unread"], mine(ben)["last"]["text"]) == (2, "two")
    as_(room, ben).mark_read(first["id"])
    assert mine(ben)["unread"] == 1
    as_(room, ben).mark_read(last["id"])
    as_(room, ben).mark_read(first["id"])  # never back
    assert mine(ben)["unread"] == 0
    assert ("discuss.room/read", {"room_id": room.id, "last_read_id": last["id"]}) in sent(
        env, f"user:{ben.id}"
    )
    env["discuss.message"].create(
        [{"room_id": room.id, "author_id": ana.id, "text": str(n)} for n in range(120)]
    )
    assert mine(ben)["unread"] == 100  # shown as 99+


def test_history_pages_both_ways(env, people, room):
    ana = people[0]
    ids = env["discuss.message"].create(
        [{"room_id": room.id, "author_id": ana.id, "text": str(n)} for n in range(30)]
    ).ids  # fmt: skip
    me = as_(room, ana)

    def page(**args):
        found = me.history(limit=10, **args)
        return [m["id"] for m in found["messages"]], found["older"], found["newer"]

    assert page() == (ids[20:], True, False)
    assert page(before=ids[5]) == (ids[:5], False, True)
    assert page(after=ids[25]) == (ids[26:], True, False)
    assert page(around=ids[15]) == (ids[10:20], True, True)
    assert page(around=ids[29]) == (ids[24:], True, False)


def test_mentions_reach_members_only_and_all_skips_who_muted(env, people, room):
    ana, ben, cleo, dora = people
    as_(room, ana).add_members([dora.id])
    as_(room, dora).set_choices(muted=True)

    def unread(user):
        return env["mail.inbox"].with_user(user).unread_count()

    said = as_(room, ana).post("@Ben and @Cleo", mention_ids=[ben.id, cleo.id])
    assert said["mentions"] == [ben.id]
    assert (unread(ben), unread(cleo)) == (1, 0)
    [item] = env["mail.inbox"].search([("user_id", "=", ben.id)])
    assert item.url == f"/web/discuss/{room.id}?message={said['id']}"
    assert item.summary == "Ana mentioned you in Plans"
    as_(room, ana).post("@all", everyone=True)
    assert (unread(ana), unread(ben), unread(dora)) == (0, 2, 0)
    as_(room, ben).mark_read(said["id"])
    assert unread(ben) == 0
    changed = messages(env, ana, said["id"]).edit("@Ben @Dora", [ben.id, dora.id])
    assert changed["edited"] and (unread(ben), unread(dora)) == (0, 1)


def test_files_must_be_ones_own_and_follow_the_message(env, people, room):
    ana, ben, cleo, _ = people
    files = env["sys.attachment"]
    mine = files.with_user(ana).create({"name": "a.txt", "content": b"hello"})
    theirs = files.with_user(ben).create({"name": "b.txt", "content": b"hello"})
    with pytest.raises(AccessError):
        as_(room, ana).post("", attachment_ids=[theirs.id])
    said = as_(room, ana).post("", attachment_ids=[mine.id])
    assert [f["name"] for f in said["files"]] == ["a.txt"]
    assert mine.with_user(ben).name == "a.txt"
    with pytest.raises(AccessError):
        mine.with_user(cleo).check_access("read")
    with pytest.raises(AccessError):  # already in a message
        as_(room, ana).post("", attachment_ids=[mine.id])
    messages(env, ana, said["id"]).remove()
    assert not files.search([("id", "=", mine.id)])
    # several come in the order they were sent
    more = files.with_user(ana).create([{"name": f"{n}.txt", "content": b"x"} for n in "123"])
    said = as_(room, ana).post("", attachment_ids=more.ids)
    assert [f["name"] for f in said["files"]] == ["1.txt", "2.txt", "3.txt"]


def test_editing_reacting_pinning_and_deleting(env, people, room):
    ana, ben, *_ = people
    said = as_(room, ana).post("frist")
    answer = as_(room, ben).post("which?", reply_to=said["id"])
    assert answer["reply"] == {"id": said["id"], "author": "Ana", "text": "frist"}
    with pytest.raises(AccessError):
        messages(env, ben, said["id"]).edit("mine")
    changed = messages(env, ana, said["id"]).edit("first **now**")
    assert (changed["body"], changed["edited"]) == ("<p>first <strong>now</strong></p>", True)
    messages(env, ana, said["id"]).react("🎉")
    both = messages(env, ben, said["id"]).react("🎉")
    assert [(r["emoji"], [u["name"] for u in r["users"]]) for r in both["reactions"]] == [
        ("🎉", ["Ana", "Ben"])
    ]
    assert len(messages(env, ben, said["id"]).react("🎉")["reactions"][0]["users"]) == 1
    with pytest.raises(UserError):
        messages(env, ben, said["id"]).react("<b>")
    messages(env, ben, said["id"]).pin()
    assert [m["id"] for m in as_(room, ana).pinned_messages()] == [said["id"]]
    with pytest.raises(AccessError):
        messages(env, ben, said["id"]).remove()
    messages(env, ana, answer["id"]).remove()  # an owner may
    messages(env, ana, said["id"]).remove()
    assert as_(room, ana).pinned_messages() == []
    shown = as_(room, ana).history()["messages"]
    assert [(m["deleted"], m["body"], m["reactions"]) for m in shown] == [(True, "", [])] * 2
    assert shown[1]["reply"]["text"] is None
    with pytest.raises(UserError):
        messages(env, ana, said["id"]).edit("back")


def test_searching_messages(env, people, room):
    ana, ben, *_ = people
    as_(room, ana).post("The blue lorry leaves on Monday")
    gone = as_(room, ana).post("The blue bicycle")
    messages(env, ana, gone["id"]).remove()
    found = rooms(env, ben).find_messages("blue monday")
    assert [(m["text"], m["room"]) for m in found] == [("The blue lorry leaves on Monday", "Plans")]
    assert rooms(env, ben).find_messages("blue train") == []


# ---------------------------------------------------------------- records
def test_records_are_shown_with_the_rights_of_the_reader(env, people, room):
    ana, ben, *_ = people
    contact = env["contact.contact"].create({"name": "Client X"})
    path = env["sys.action"]._record_paths("contact.contact", [contact.id])[contact.id]
    said = as_(room, ana).post(f"Look at {path}, please")
    assert said["records"] == [{"model": "contact.contact", "id": contact.id}]
    [card] = env["discuss.message"].with_user(ben).cards(said["records"])
    assert (card["name"], card["url"]) == ("Client X", path)
    about = env["discuss.message"].with_user(ben).about("contact.contact", contact.id)
    assert [(m["id"], m["room"]) for m in about] == [(said["id"], "Plans")]
    assert env["discuss.message"].with_user(people[2]).about("contact.contact", contact.id) == []
    # Ana shares a saved search of her own: Ben sees no card; Ben cannot attach it at all
    own = env["sys.saved_search"].create(
        {"name": "Mine", "model": "contact.contact", "user_id": ana.id, "domain": "[]"}
    )
    shared = [{"model": "sys.saved_search", "id": own.id}]
    assert as_(room, ana).post("see", records=shared)["records"] == shared
    assert len(env["discuss.message"].with_user(ana).cards(shared)) == 1
    assert env["discuss.message"].with_user(ben).cards(shared) == []
    with pytest.raises(AccessError):
        env["discuss.message"].with_user(ben).about("sys.saved_search", own.id)
    assert as_(room, ben).post("see", records=shared)["records"] == []


# ---------------------------------------------------------------- queries
def test_queries_do_not_grow_with_members_rooms_or_messages(env, people):
    ana = people[0]
    group = env.ref("base.group_user").id
    crowd = env["auth.user"].create(
        [{"name": f"P{n}", "login": f"p{n}", "group_ids": [Command.link(group)]}
         for n in range(60)]
    )  # fmt: skip
    small = env["discuss.room"].browse(rooms(env, ana).create_room("S", user_ids=crowd[:1].ids))
    large = env["discuss.room"].browse(rooms(env, ana).create_room("L", user_ids=crowd.ids))
    counts = []
    for room in (small, small, large):  # the first one fills the caches
        env.flush_all()
        env.invalidate_all()
        before = env.cr.query_count
        as_(room, ana).post("@all hello", everyone=True)
        env.flush_all()
        counts.append(env.cr.query_count - before)
    assert counts[2] <= counts[1]

    def measured(call):
        env.flush_all()
        env.invalidate_all()
        before = env.cr.query_count
        call()
        return env.cr.query_count - before

    one = measured(lambda: rooms(env, ana).overview())
    for user in crowd[:15]:
        chat = env["discuss.room"].browse(rooms(env, ana).open_direct([user.id]))
        as_(chat, ana).post(f"Hi {user.name}")
        as_(large, user).post("me too", reply_to=as_(large, ana).post("who?")["id"])
    assert measured(lambda: rooms(env, ana).overview()) <= one + 2  # the people of direct chats
    few = measured(lambda: as_(large, ana).history(limit=4))
    assert measured(lambda: as_(large, ana).history(limit=30)) <= few + 1
    with assert_query_count(env.cr, 0):
        assert env["discuss.message"].browse().sudo()._payload() == []


# ---------------------------------------------------------------- retention and privacy
def test_retention_by_kind_keeps_pinned_messages(env, people, room):
    ana = people[0]
    old = fields.Datetime.now() - timedelta(days=40)
    messages_ = env["discuss.message"]
    common = {"room_id": room.id, "author_id": ana.id, "date": old}
    gone, kept = messages_.create(
        [{**common, "text": "old"}, {**common, "text": "pinned", "pinned_date": old}]
    )
    file = env["sys.attachment"].create({"name": "x", "content": b"x"})
    gone.write({"attachment_ids": [Command.link(file.id)]})
    assert messages_._gc() == 0  # kept for good by default
    env["sys.config"].set_param("discuss.keep_open_days", "30")
    messages_._gc()
    assert gone.exists()
    env["sys.config"].set_param("discuss.keep_private_days", "30")
    assert messages_._gc() == 1
    assert not gone.exists() and kept.exists() and not file.exists()


def test_personal_data_is_exported_and_erased(env, people, room):
    ana = people[0]
    contact = env["contact.contact"].create({"name": "Ana Longname"})
    before = ana.contact_id
    ana.write({"contact_id": contact.id})
    env.flush_all()
    as_(room, ana).post("Greetings from Ana Longname")
    found = [r for r in personal_data(contact)["references"] if r["model"] == "discuss.message"]
    assert "Greetings from" in found[0]["records"][0][1]
    ana.write({"contact_id": before.id})
    erase_personal_data(contact)
    [message] = env["discuss.message"].search([("room_id", "=", room.id)])
    assert "Longname" not in message.text + message.body


def test_demo_rooms(env):
    demo = env.ref("base.user_demo")
    found = {r["name"]: r for r in rooms(env, demo).overview()}
    assert {"General", "Offers"} <= set(found)
    offers = env["discuss.room"].browse(found["Offers"]["id"])
    first = as_(offers, demo).history()["messages"][0]
    assert first["records"][0]["model"] == "contact.contact"


def test_the_client_screen_is_described_by_its_action(env):
    action = env["sys.action"].load_action("discuss")
    assert (action["type"], action["tag"]) == ("client", "discuss")


def test_people_to_talk_with(env, people):
    env["auth.user"].create({"name": "Anatole Portal", "login": "anatole"})  # not internal
    assert [p["name"] for p in rooms(env, people[1]).find_people("ana")] == ["Ana"]


def test_quiet_hours_are_a_preference(env, people):
    ana = people[0]
    assert ana._session_values()["quiet"] is None
    users = env["auth.user"].with_user(ana)
    users.update_preferences({"quiet_from": 20, "quiet_to": 7.5})
    assert ana._session_values()["quiet"] == [20.0, 7.5]
    with pytest.raises(UserError):
        users.update_preferences({"quiet_from": 30})


def test_two_people_post_at_the_same_time(registry):
    """The second waits for the first (it would fail on a row both write), and the messages
    appear in the order of their ids."""
    if registry.database.dialect != "postgresql":
        pytest.skip("one writer at a time")
    with registry.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        admin, demo = env.ref("base.user_admin"), env.ref("base.user_demo")
        id_ = env["discuss.room"].with_user(admin).create_room("Busy", user_ids=[demo.id])
        ids = {"admin": admin.id, "demo": demo.id}
        cr.commit()
    waiting = threading.Event()
    posted: dict[str, int] = {}

    def second() -> None:
        with registry.cursor() as cr:
            env = Environment(cr, ids["demo"], {})
            env["discuss.room"].browse(id_).overview()  # its snapshot is from before the first
            waiting.set()
            posted["demo"] = env["discuss.room"].browse(id_).post("second")["id"]
            cr.commit()

    thread = threading.Thread(target=second)
    try:
        with registry.cursor() as cr:
            env = Environment(cr, ids["admin"], {})
            posted["admin"] = env["discuss.room"].browse(id_).post("first")["id"]
            thread.start()
            assert waiting.wait(10)
            thread.join(0.3)
            assert thread.is_alive()  # it waits for its turn
            cr.commit()
        thread.join(10)
        assert posted["admin"] < posted["demo"]
    finally:
        with registry.cursor() as cr:
            Environment(cr, 1, {}, su=True)["discuss.room"].browse(id_).unlink()
            cr.commit()
