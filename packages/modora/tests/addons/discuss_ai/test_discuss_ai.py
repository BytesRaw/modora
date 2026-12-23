# SPDX-License-Identifier: Apache-2.0
# pyright: reportOptionalMemberAccess=false
"""P17.6: @Ora in a room answers there with what everybody in it may read and changes nothing;
the read_room tool."""

from __future__ import annotations

import pytest

from modora.addons.ai.agent import Agent
from modora.addons.discuss_ai.models import chat as room_chat
from modora.orm import Command, Environment
from modora.tools import json


@pytest.fixture(scope="module")
def registry(install_modules):
    with install_modules("discuss", "ai", "contact") as registry:
        yield registry


@pytest.fixture
def env(registry):
    for key in [k for k in registry.cache if k.startswith("ai.provider:")]:
        del registry.cache[key]
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.rollback()
        cr.close()


@pytest.fixture
def people(env):
    group = env.ref("base.group_user").id
    return env["auth.user"].create(
        [{"name": name, "login": name.lower(), "group_ids": [Command.link(group)]}
         for name in ("Ana", "Ben", "Cleo")]
    )  # fmt: skip


@pytest.fixture
def ora(env):
    return env.ref("ai.user_ora")


def scripted(env, *steps):
    provider = env["ai.provider"].create({"name": "Scripted", "kind": "fake",
                                          "fake_script": list(steps)})  # fmt: skip
    llm = env["ai.llm"].create({"name": "Scripted model", "model_id": "fake-1", "kind": "fake",
                                "provider_id": provider.id})  # fmt: skip
    env["sys.config"].set_param("ai.llm_agent", str(llm.id))
    return provider


def make_room(env, owner, *others, kind="private"):
    rooms = env["discuss.room"].with_user(owner)
    id_ = rooms.create_room("Plans", kind, user_ids=[user.id for user in others])
    return env["discuss.room"].browse(id_)


def answer(env):
    """Run the turn asked last, as its user."""
    run = env["ai.run"].search([], order="id desc", limit=1)
    outcome = Agent(env.registry, run.user_id.id, {"lang": "en_US"}, run.id, cursor=env.cr).run()
    env.invalidate_all()
    return outcome


def last(room, user):
    return room.with_user(user).history()["messages"][-1]


def requested(provider, i=0):
    return provider._client().requests[i]


def test_ora_answers_in_the_room(env, people, ora):
    ana, ben, _cleo = people
    provider = scripted(env, "On **Friday**, as Ben said.")
    room = make_room(env, ana, ben)
    room.with_user(ben).post("We meet on Friday")
    [proposed] = room.with_user(ana).can_mention("or")
    assert proposed == {"id": ora.id, "name": "Ora"}
    asked = room.with_user(ana).post("@Ora when do we meet?", mention_ids=[ora.id])
    assert f'data-user="{ora.id}"' in asked["body"] and asked["mentions"] == []
    assert not env["mail.inbox"].search([("user_id", "=", ora.id)])
    assert answer(env) == "done"

    said = last(room, ben)
    assert said["author"] == {"id": ora.id, "name": "Ora", "bot": True}
    assert said["reply"]["id"] == asked["id"] and "<strong>Friday</strong>" in said["body"]
    # the model got what was said before and the question once, and only tools that read
    request = requested(provider)
    [question] = request.messages
    assert "Ben: We meet on Friday" in question.text
    assert question.text.count("when do we meet?") == 1
    names = {tool.name for tool in request.tools}
    assert {"search_records", "read_room"} <= names
    assert not names & {"create_record", "update_records", "delete_records", "open_record"}
    assert '"Plans"' in request.system and "2 people" in request.system
    # writing meanwhile, and the chat stays out of the asker's panel
    working = [row for row in env.cr.precommit.data["sys.bus"]
               if row["message"]["type"] == "discuss.room/typing"]  # fmt: skip
    assert working[0]["message"]["payload"]["uid"] == ora.id
    assert env["ai.chat"].with_user(ana).panel()["chats"] == []
    assert last(room, ana)["id"] == said["id"]


def test_the_next_question_starts_afresh(env, people):
    ana, ben, __cleo = people
    provider = scripted(env, "Yes.", "No.")
    room = make_room(env, ana, ben)
    for text in ("@Ora is it on?", "@Ora and tomorrow?"):
        room.with_user(ana).post(text)
        assert answer(env) == "done"
    [chat] = env["ai.chat"].search([("room_id", "=", room.id)])
    assert chat.message_ids.mapped("content") == ["@Ora and tomorrow?", "No."]
    [question] = requested(provider, 1).messages
    assert "Ora: Yes." in question.text  # read from the room


def test_only_what_everybody_in_the_room_may_read(env, people):
    ana, ben, _cleo = people
    env["sys.saved_search"].create(
        {"name": "Secret plan", "model": "contact.contact", "user_id": ana.id, "domain": []}
    )
    search = {"tool": "search_records",
              "arguments": {"model": "sys.saved_search", "domain": [], "fields": ["name"]}}  # fmt: skip
    provider = scripted(env, search, "Nothing here.")
    room = make_room(env, ana, ben)
    # alone, Ana finds her own search
    alone = env["sys.saved_search"].with_user(ana).search_count([("name", "=", "Secret plan")])
    assert alone == 1
    room.with_user(ana).post("@Ora which searches are there?")
    assert answer(env) == "done"
    [result] = requested(provider, 1).messages[-1].tool_results
    assert "Secret plan" not in result.content


def test_read_room_stays_within_the_audience(env, people):
    ana, ben, cleo = people
    room, other = make_room(env, ana, ben), make_room(env, ana, cleo)
    other.with_user(cleo).post("The price is 12")
    other.write({"name": "Prices"})
    env.flush_all()
    tools = {tool.name: tool for tool in env["ai.toolbox"].with_user(ana)._tools()}
    read = tools["read_room"]
    assert read.reads_only
    mine = Environment(env.cr, ana.id, {"lang": "en_US"})
    assert {row["name"] for row in read.run(mine, {})} >= {"Plans", "Prices"}
    page = read.run(mine, {"room": "prices", "unread": True})
    assert [(m["author"], m["text"]) for m in page["messages"]] == [("Cleo", "The price is 12")]
    assert read.run(mine, {"room": other.id, "search": "price"})["messages"]
    for_both = mine(context={**mine.context, "access_audience": [ana.id, ben.id]})
    assert {row["name"] for row in read.run(for_both, {})} & {"Plans", "Prices"} == {"Plans"}
    with pytest.raises(Exception, match="No room"):
        read.run(for_both, {"room": "Prices"})
    assert room.with_user(ana).room_info()["unread"] == 0


def test_a_large_room_gets_no_tools_on_records(env, people, monkeypatch):
    monkeypatch.setattr(room_chat, "MAX_READERS", 1)
    ana, ben, __cleo = people
    provider = scripted(env, "Hello.")
    make_room(env, ana, ben).with_user(ana).post("@Ora hello")
    assert answer(env) == "done"
    assert [tool.name for tool in requested(provider).tools] == ["read_room"]


def test_a_chat_pointed_at_a_foreign_room_reads_and_says_nothing(env, people):
    ana, ben, cleo = people
    provider = scripted(env, "Hm.")
    room = make_room(env, ana, ben)
    secret = room.with_user(ben).post("The secret is out")
    chat = env["ai.chat"].with_user(cleo).create(
        {"room_id": room.id, "question_id": secret["id"]}
    )  # fmt: skip
    chat.send("What did they say?")
    answer(env)
    assert "secret" not in json.dumps([m.to_json() for m in requested(provider).messages]).decode()
    assert last(room, ana)["id"] == secret["id"]


def test_failures_and_people_without_the_assistant(env, people):
    ana, ben, __cleo = people
    room = make_room(env, ana, ben)
    scripted(env)  # nothing to answer: the provider fails
    first = room.with_user(ana).post("@Ora are you there?")
    room.with_user(ana).post("@Ora hello?")  # still answering the first one
    assert "still answering" in last(room, ben)["text"]
    answer(env)
    said = last(room, ben)
    assert said["text"].startswith("I could not answer") and said["reply"]["id"] == first["id"]
    env["ai.chat"].search([]).unlink()
    env.ref("base.group_user").write({"implied_ids": [Command.unlink(env.ref("ai.group_user").id)]})
    env.invalidate_all()
    assert all(row["name"] != "Ora" for row in room.with_user(ben).can_mention("o"))
    before = env["ai.run"].search_count([])
    room.with_user(ben).post("@Ora hello?")
    assert env["ai.run"].search_count([]) == before
