# SPDX-License-Identifier: Apache-2.0
"""P12.9 done-when: an administrator asks Ora for a custom field and an automation rule; each is
approved, audited, and works. Other users get neither. (The model is scripted; the eval suite
of ``tools/ai_evals.py`` asks real ones.)"""

from __future__ import annotations

import pytest

from modora import __version__
from modora.addons.ai.agent import Agent
from modora.exceptions import AccessError
from modora.orm import Environment
from modora.orm import custom_fields as cf
from modora.orm import events as ev
from modora.tests import run_jobs

FIELD = {
    "tool": "create_custom_field",
    "arguments": {
        "model": "contact.contact",
        "label": "Loyalty level",
        "type": "selection",
        "options": ["gold: Gold", "silver: Silver", "none: No level"],
        "help": "Agreed with sales once a year.",
    },
}
RULE = {
    "tool": "create_automation_rule",
    "arguments": {
        "model": "contact.contact",
        "name": "New companies start at silver",
        "trigger": "create",
        "condition": [["is_company", "=", True]],
        "actions": [
            {"kind": "set_values", "values": {"custom_loyalty_level": "silver"}},
            {"kind": "set_values", "values": {"comment": "Welcome aboard"}},
        ],
    },
}


@pytest.fixture(scope="module")
def registry(install_modules):
    with install_modules("ai", "contact", "mail", with_demo=True) as registry:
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
        with registry.cursor() as own:  # forget the field and the rule's subscription
            cf.reload(registry, own)
            ev.reload(registry, own)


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
    # the turn ran here: a worker would commit the test's transaction before running its job
    env["sys.job"].search([("model", "=", "ai.run")]).unlink()
    env.invalidate_all()
    return outcome


def approve(env, run_id, user):
    [action] = env["ai.action"].search([("run_id", "=", run_id), ("state", "=", "pending")])
    action.with_user(user).approve()
    outcome = turn(env, run_id)
    assert action.state == "done", action.result
    return action, outcome


def test_an_administrator_asks_for_a_field_and_a_rule_and_both_work(env):
    admin, demo = env.ref("base.user_admin"), env.ref("base.user_demo")
    contacts = env["contact.contact"]
    scripted(env, FIELD, RULE, "Contacts have a loyalty level now; new companies start at silver.")
    chat = env["ai.chat"].with_user(admin).create({})
    run_id = chat.send("Add a loyalty level (gold, silver, none) to contacts; new companies "
                       "start at silver with a welcome in their notes.")["run_id"]  # fmt: skip

    # the field: proposed in words, made only once approved
    assert turn(env, run_id) == "waiting"
    assert "custom_loyalty_level" not in contacts._fields
    field_action, outcome = approve(env, run_id, admin)
    assert field_action.summary == (
        'Add the custom field "Loyalty level" (selection: gold: Gold, silver: Silver, '
        "none: No level) to Contact records."
    )
    assert "custom_loyalty_level" in field_action.result  # the model learns the technical name

    # the rule, using that field
    assert outcome == "waiting"
    assert not env["sys.automation_rule"].search([("name", "=", RULE["arguments"]["name"])])
    rule_action, outcome = approve(env, run_id, admin)
    assert outcome == "done"
    assert rule_action.summary.startswith(
        'Create the automation rule "New companies start at silver" on Contact records: when a '
        'record is created, if [["is_company","=",true]]:'
    )
    [rule] = env["sys.automation_rule"].search([("name", "=", RULE["arguments"]["name"])])
    assert rule.create_uid == admin and rule.active

    # both work, for any user
    mine = env(user=demo.id, su=False)["contact.contact"]
    described = mine.fields_get(["custom_loyalty_level"])["custom_loyalty_level"]
    assert described["selection"] == [["gold", "Gold"], ["silver", "Silver"], ["none", "No level"]]
    company, person = mine.create([{"name": "Acme", "is_company": True}, {"name": "Ann"}])
    run_jobs(env)
    assert company.custom_loyalty_level == "silver" and not person.custom_loyalty_level
    assert company.comment == "Welcome aboard" and not person.comment
    assert [(r.state, r.record_count) for r in rule.run_ids] == [("done", 1)]
    person.write({"custom_loyalty_level": "gold"})
    assert mine.search([("custom_loyalty_level", "=", "gold")]) == person

    # both changes are in the audit log
    events = env["sys.audit"].search([("event", "=", "ai")])
    assert {e.values["tool"] for e in events} == {"create_custom_field", "create_automation_rule"}
    assert set(events.mapped("user_id").ids) == {admin.id}


def test_a_rule_that_cannot_work_is_corrected(env):
    """Tags have no chatter: the approved rule fails, the model reads why and tries again."""
    admin = env.ref("base.user_admin")
    arguments = {**RULE["arguments"], "model": "contact.tag", "condition": [],
                 "actions": [{"kind": "message", "body": "Welcome"}]}  # fmt: skip
    fixed = {**arguments, "actions": [{"kind": "set_values", "values": {"color": 3}}]}
    provider = scripted(env, {**RULE, "arguments": arguments}, {**RULE, "arguments": fixed}, "ok")
    run_id = env["ai.chat"].with_user(admin).create({}).send("Welcome companies")["run_id"]
    assert turn(env, run_id) == "waiting"
    [action] = env["ai.action"].search([("run_id", "=", run_id)])
    action.with_user(admin).approve()
    assert turn(env, run_id) == "waiting"
    assert action.state == "failed" and not env["sys.automation_rule"].search([])
    [result] = provider._client().requests[-1].messages[-1].tool_results
    assert result.is_error and "no messages or activities" in result.content
    assert approve(env, run_id, admin)[1] == "done"
    assert len(env["sys.automation_rule"].search([])) == 1


def test_a_declined_field_is_not_made(env):
    admin = env.ref("base.user_admin")
    scripted(env, FIELD, "As you wish.")
    run_id = env["ai.chat"].with_user(admin).create({}).send("Add a loyalty level")["run_id"]
    assert turn(env, run_id) == "waiting"
    env["ai.action"].search([("run_id", "=", run_id)]).with_user(admin).decline()
    assert turn(env, run_id) == "done"
    assert not env["sys.custom_field"].search([])
    assert "custom_loyalty_level" not in env["contact.contact"]._fields


def test_other_users_build_nothing(env):
    demo = env.ref("base.user_demo")
    scripted(env, FIELD, {**RULE, "arguments": {**RULE["arguments"], "actions": [
        {"kind": "set_values", "values": {"comment": "x"}}]}}, "Ask an administrator.")  # fmt: skip
    run_id = env["ai.chat"].with_user(demo).create({}).send("Add a loyalty level")["run_id"]
    assert turn(env, run_id) == "done"  # nothing to approve: both were refused at once
    assert not env["ai.action"].search([("run_id", "=", run_id)])
    assert not env["sys.custom_field"].search([])
    assert "create_custom_field" not in {
        tool.name for tool in env(user=demo.id, su=False)["ai.toolbox"]._tools()
    }


def test_the_rule_tool_takes_safe_actions_only(env):
    admin = env(user=env.ref("base.user_admin").id, su=False)
    tools = {tool.name: tool for tool in admin["ai.toolbox"]._tools()}
    rule = tools["create_automation_rule"]
    for action in ({"kind": "webhook"}, {"kind": "template"}, {}):
        with pytest.raises(Exception, match="Action kinds"):
            rule.preview(admin, {**RULE["arguments"], "actions": [action]})
    plain = env(user=env.ref("base.user_demo").id, su=False)
    with pytest.raises(AccessError):
        rule.run(plain, RULE["arguments"] | {"condition": []})


def test_the_system_prompt_says_who_and_when(env):
    admin = env.ref("base.user_admin")
    prompt = env["ai.chat"].with_user(admin).create({})._system_prompt()
    assert admin.name in prompt and env.company.name in prompt
    assert f"the AI assistant built into Modora {__version__}" in prompt
    assert env["ai.chat"]._today("UTC") in prompt or env["ai.chat"]._today(admin.tz) in prompt
    assert env["ai.chat"]._today("Not/AZone") == env["ai.chat"]._today("UTC")


def test_the_system_prompt_sends_other_users_to_an_administrator(env):
    admin = env.ref("base.user_admin")
    plain = env(user=env.ref("base.user_demo").id, su=False)
    assert "administrator" not in env["ai.chat"].with_user(admin).create({})._system_prompt()
    prompt = plain["ai.chat"].create({})._system_prompt()
    assert "an administrator can make it" in prompt


def test_ora_makes_a_field_with_a_formula(env):
    admin = env.ref("base.user_admin")
    asked = {"model": "contact.contact", "label": "People", "type": "integer", "unique": True}
    wrong = {"tool": FIELD["tool"], "arguments": {**asked, "formula": "count(peoples)"}}
    right = {"tool": FIELD["tool"], "arguments": {**asked, "formula": "count(child_ids)"}}
    scripted(env, wrong, right, "Companies count their people now.")
    run_id = env["ai.chat"].with_user(admin).create({}).send("Count the people")["run_id"]
    assert turn(env, run_id) == "waiting"  # the mistake went back to the model, not to a person
    action, outcome = approve(env, run_id, admin)
    assert outcome == "done" and "computed: count(child_ids)" in action.summary
    company = env["contact.contact"].create({"name": "Acme", "is_company": True})
    env["contact.contact"].create([{"name": n, "parent_id": company.id} for n in "AB"])
    assert company.custom_people == 2
