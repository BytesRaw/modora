# SPDX-License-Identifier: Apache-2.0
"""Ora with deals (P14): the tools of ``crm.deal``, used by a scripted model."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest

from modora.addons.ai.agent import Agent
from modora.orm import Command, Environment, fields


@pytest.fixture(scope="module")
def registry(install_modules):
    with install_modules("crm", "ai", with_demo=True) as registry:
        yield registry


@pytest.fixture
def env(registry):
    for key in [k for k in registry.cache if k.startswith("ai.provider:")]:
        del registry.cache[key]
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.close()


def scripted(env, *steps):
    provider = env["ai.provider"].create({"name": "Scripted", "kind": "fake",
                                          "fake_script": list(steps)})  # fmt: skip
    llm = env["ai.llm"].create({"name": "Scripted model", "model_id": "fake-1", "kind": "fake",
                                "provider_id": provider.id})  # fmt: skip
    env["sys.config"].set_param("ai.llm_agent", str(llm.id))
    return provider


def turn(env, run_id):
    run = env["ai.run"].browse(run_id)
    outcome = Agent(env.registry, run.user_id.id, {"lang": "en_US"}, run_id, cursor=env.cr).run()
    env.invalidate_all()
    return outcome


def results(provider) -> list[object]:
    """What the tools answered, as the model read it last."""
    last = provider._client().requests[-1].messages[-1]
    return [json.loads(result.content) for result in last.tool_results]


def test_ora_sums_up_a_deal_and_leaves_a_draft(env):
    demo, deal = env.ref("base.user_demo"), env.ref("crm.deal_13")
    deal.with_user(demo).message_post("They want delivery in March.", message_type="note")
    provider = scripted(
        env,
        {"tool": "crm_deal_brief", "arguments": {"ids": [deal.id]}},
        {"tool": "crm_deal_draft_follow_up",
         "arguments": {"ids": [deal.id], "subject": "Delivery in March",
                       "body": "Hello Alice, March works for us.", "days": 1}},
        "I left a draft for you.",
    )  # fmt: skip
    chat = env["ai.chat"].with_user(demo).create({})
    run_id = chat.send("Sum up Second warehouse and draft a follow-up")["run_id"]
    assert turn(env, run_id) == "waiting"  # writing is asked first
    [facts] = results(provider)
    text = json.dumps(facts)
    for told in ("Second warehouse", "Bluefin Logistics", "Negotiation", "delivery in March",
                 "Send the revised offer", "42000"):  # fmt: skip
        assert told in text
    env["ai.action"].search([("run_id", "=", run_id)]).with_user(demo).approve()
    assert turn(env, run_id) == "done"
    drafts = env["mail.activity"].search([("res_model", "=", "crm.deal"), ("res_id", "=", deal.id),
                                          ("summary", "=", "Send: Delivery in March")])  # fmt: skip
    assert (drafts.user_id, drafts.note) == (demo, "Hello Alice, March works for us.")
    assert drafts.date_deadline == fields.Date.today() + timedelta(days=1)


def test_next_steps_have_reasons(env):
    stage = env.ref("crm.stage_qualified")
    field = env["sys.model.field"].search([("model", "=", "crm.deal"),
                                           ("name", "=", "expected_close")])  # fmt: skip
    stage.required_field_ids = [Command.set(field.ids)]
    [new] = env.ref("crm.deal_24").next_steps()
    assert new == {"deal": "Yard cameras", "stage": "New", "steps": [
        "Give it an owner.", "Plan the next activity: nothing is planned.",
        "Agree on a closing date.", "To enter Qualified: needs Expected close.",
    ]}  # fmt: skip
    [late] = env.ref("crm.deal_13").next_steps()
    assert late["steps"][0].startswith("Do “Send the revised offer”, due on")
    [won] = env.ref("crm.deal_1").next_steps()
    assert won["steps"] == ["It is closed: nothing to do."]


def test_ora_sees_the_deals_of_its_user_only(env):
    seller = env["auth.user"].create({
        "name": "New here", "login": "new.here",
        "group_ids": [Command.set([env.ref("crm.group_own").id])],
    })  # fmt: skip
    provider = scripted(
        env, {"tool": "crm_deal_brief", "arguments": {"ids": [env.ref("crm.deal_13").id]}}, "No."
    )
    chat = env["ai.chat"].with_user(seller).create({})
    assert turn(env, chat.send("Sum up Second warehouse")["run_id"]) == "done"
    last = provider._client().requests[-1].messages[-1].tool_results[0]
    assert "not allowed" in last.content and "Bluefin" not in last.content
