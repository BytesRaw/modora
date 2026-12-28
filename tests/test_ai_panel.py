# SPDX-License-Identifier: Apache-2.0
"""PLAN P12.6, the server side of Ora in the client: what the user has on screen goes with the
question (read with the user's rights), the side panel's chats and proposed changes, the
models changed by approved actions, and ``@Ora`` in a chatter answered on the record."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from modora.addons.ai.agent import Agent
from modora.data import Command
from modora.orm import Environment, Registry
from modora.tools.html import html_to_text


@pytest.fixture(scope="module")
def registry(install_modules) -> Iterator[Registry]:
    with install_modules("shop", "ai", with_demo=True) as registry:
        with registry.environment() as env:
            env["auth.user"].create({
                "name": "Clerk", "login": "clerk",
                "group_ids": [Command.set([env.ref("shop.group_shop_user").id])],
            })  # fmt: skip
            env["auth.user"].create({"name": "Mallory", "login": "mallory"})
        yield registry


@pytest.fixture
def env(registry) -> Iterator[Environment]:
    for key in [k for k in registry.cache if k.startswith("ai.provider:")]:
        del registry.cache[key]
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {}, su=True)
    finally:
        cr.rollback()
        cr.close()


def _as(env: Environment, login: str) -> Environment:
    return env(user=env["auth.user"].search([("login", "=", login)]).id, su=False)


def _scripted(env: Environment, *steps):
    provider = env["ai.provider"].create({"name": "Scripted", "kind": "fake",
                                          "fake_script": list(steps)})  # fmt: skip
    llm = env["ai.llm"].create({"name": "Scripted", "model_id": "fake-1", "kind": "fake",
                                "provider_id": provider.id})  # fmt: skip
    env["sys.config"].set_param("ai.llm_agent", str(llm.id))
    return provider


def _turn(env: Environment, run_id: int) -> str:
    run = env["ai.run"].browse(run_id)
    outcome = Agent(env.registry, run.user_id.id, {}, run_id, cursor=env.cr).run()
    env.invalidate_all()
    return outcome


def _bus(env: Environment, kind: str) -> list[dict]:
    return [row["message"]["payload"] for row in env.cr.precommit.data.get("sys.bus", [])
            if row["message"]["type"] == f"ai.chat/{kind}"]  # fmt: skip


@pytest.fixture
def order(env):
    clerk = _as(env, "clerk")
    return clerk["shop.order"].create(
        {"customer_id": env["contact.contact"].search([], limit=1).id}
    )


def test_the_screen_goes_with_the_question(env, order):
    clerk = _as(env, "clerk")
    provider = _scripted(env, "It is a draft.")
    chat = clerk["ai.chat"].create({})
    context = {"model": "shop.order", "id": order.id, "action": "Orders"}
    run_id = chat.send("What is this order's state?", context=context)["run_id"]
    _turn(env, run_id)
    [question] = provider._client().requests[0].messages
    assert question.text.startswith(
        f'[On screen: Orders (Shop order, shop.order), the record "{order.display_name}" '
        f"(id {order.id}).]"
    )
    assert chat.message_ids[0].content == "What is this order's state?"  # as typed
    assert chat.context == context
    # a list with a selection
    run_id = chat.send("And these?", context={"model": "shop.order", "ids": [order.id]})["run_id"]
    _turn(env, run_id)
    assert f"selected: {order.display_name} (id {order.id})" in (
        provider._client().requests[-1].messages[-1].text
    )


def test_the_screen_never_tells_what_the_user_may_not_read(env, order):
    mallory = _as(env, "mallory")
    chats = mallory["ai.chat"]
    for context in (
        {"model": "shop.order", "id": order.id},  # no shop rights
        {"model": "sys.config", "ids": [1]},
        {"model": "no.such.model", "id": 1},
        {"model": "shop.order", "id": "1; drop"},
        "shop.order",
    ):
        assert chats._screen_text(context) == ""


def test_the_panel_lists_chats_and_proposed_changes(env, order):
    clerk = _as(env, "clerk")
    _scripted(env, {"tool": "update_records", "arguments": {
        "model": "shop.order", "ids": [order.id], "values": {"note": "Rush delivery"}}},
        "Done: the note says Rush delivery.")  # fmt: skip
    chat = clerk["ai.chat"].create({})
    panel = clerk["ai.chat"].panel()
    assert panel["name"] == "Ora" and panel["available"]
    assert [c["id"] for c in panel["chats"]] == [chat.id]
    run_id = chat.send("Mark it as a rush order")["run_id"]
    assert _turn(env, run_id) == "waiting"
    loaded = chat.load_chat()
    assert loaded["state"] == "waiting" and loaded["name"] == "Mark it as a rush order"
    assert [(m["role"], m["content"]) for m in loaded["messages"]] == [
        ("user", "Mark it as a rush order"),
        ("assistant", ""),
    ]
    [proposed] = loaded["messages"][1]["actions"]
    assert proposed["state"] == "pending" and "Rush delivery" in proposed["summary"]
    clerk["ai.action"].browse(proposed["id"]).approve()
    assert _turn(env, run_id) == "done"
    [done] = _bus(env, "done")[-1:]
    assert done["changed"] == ["shop.order"]  # the client reloads what shows orders
    loaded = chat.load_chat()
    assert loaded["state"] == "done"
    assert loaded["messages"][1]["actions"][0]["state"] == "done"
    assert loaded["messages"][-1]["content"] == "Done: the note says Rush delivery."
    # other users see neither the panel's chats nor the chat
    mallory = _as(env, "mallory")
    assert mallory["ai.chat"].panel()["chats"] == []


def test_opening_a_record_moves_the_client(env, order):
    clerk = _as(env, "clerk")
    _scripted(env, {"tool": "open_record", "arguments": {"model": "shop.order", "id": order.id}},
              "Here it is.")  # fmt: skip
    run_id = clerk["ai.chat"].create({}).send("Show me the order")["run_id"]
    _turn(env, run_id)
    [opened] = _bus(env, "open")
    assert opened["url"].endswith(f"/{order.id}") and opened["url"].startswith("/web/")


def test_ora_answers_a_mention_in_the_chatter(env, order):
    clerk = _as(env, "clerk")
    _scripted(env, "The order has no lines yet.")
    clerk["shop.order"].browse(order.id).message_post(
        body="@ora what is missing here?", message_type="note"
    )
    chat = env["ai.chat"].search([("res_model", "=", "shop.order"), ("res_id", "=", order.id)])
    assert chat.user_id == clerk.user and chat.name == order.display_name
    run = env["ai.run"].search([("chat_id", "=", chat.id)])
    _turn(env, run.id)
    notes = env["mail.message"].search([("res_model", "=", "shop.order"),
                                        ("res_id", "=", order.id)], order="id")  # fmt: skip
    answer = notes[-1]
    assert answer.author_id == env.ref("ai.user_ora")
    assert html_to_text(answer.body) == "The order has no lines yet."
    # no mention, no question; a plain e-mail address is no mention either
    clerk["shop.order"].browse(order.id).message_post(body="Mail ora@example.com later")
    assert env["ai.run"].search_count([("chat_id", "=", chat.id)]) == 1


def test_a_mention_waits_for_approval_and_reports_errors(env, order):
    clerk = _as(env, "clerk")
    _scripted(env, {"tool": "update_records", "arguments": {
        "model": "shop.order", "ids": [order.id], "values": {"note": "Rush"}}})  # fmt: skip
    record = clerk["shop.order"].browse(order.id)
    record.message_post(body="@Ora mark this as rush", message_type="note")
    run = env["ai.run"].search([("user_id", "=", clerk.uid)], order="id desc", limit=1)
    assert _turn(env, run.id) == "waiting"
    last = env["mail.message"].search([("res_model", "=", "shop.order"),
                                       ("res_id", "=", order.id)], order="id desc", limit=1)  # fmt: skip
    assert "I need your approval first" in html_to_text(last.body)
    assert "Approve or decline it in Ora" in html_to_text(last.body)
    # Ora not set up: the reason is posted on the record instead of failing the post
    env["sys.config"].set_param("ai.llm_agent", "0")
    env["ai.llm"].search([]).write({"active": False})
    record.message_post(body="@Ora again?", message_type="note")
    last = env["mail.message"].search([("res_model", "=", "shop.order"),
                                       ("res_id", "=", order.id)], order="id desc", limit=1)  # fmt: skip
    assert html_to_text(last.body).startswith("Ora is not set up yet")
