# SPDX-License-Identifier: Apache-2.0
"""P12.4: the agent loop, scripted: tools run as the user, changes wait for approval, limits,
streaming over the bus, and every tool call logged on the run (each turn runs inline on the
test's cursor; ``test_agent_jobs.py`` runs them as jobs with real transactions)."""

from __future__ import annotations

import pytest

from modora.addons.ai.agent import DECLINED, Agent
from modora.exceptions import AccessError
from modora.orm import Environment

READ = {
    "tool": "search_records",
    "arguments": {
        "model": "contact.contact",
        "domain": [["name", "=", "Acme"]],
        "fields": ["name", "email"],
    },
}
RENAME = {
    "tool": "update_records",
    "arguments": {
        "model": "contact.contact",
        "ids": [0],
        "values": {"email": "sales@acme.example"},
    },
}


@pytest.fixture(scope="module")
def registry(install_modules):
    with install_modules("ai", "contact", with_demo=True) as registry:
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
def acme(env):
    return env["contact.contact"].create({"name": "Acme", "email": "info@acme.example"})


def scripted(env, *steps):
    """A scripted provider answering ``steps`` in order, chosen as the assistant's model."""
    provider = env["ai.provider"].create({"name": "Scripted", "kind": "fake",
                                          "fake_script": list(steps)})  # fmt: skip
    llm = env["ai.llm"].create({"name": "Scripted model", "model_id": "fake-1", "kind": "fake",
                                "provider_id": provider.id})  # fmt: skip
    env["sys.config"].set_param("ai.llm_agent", str(llm.id))
    return provider


def turn(env, run_id):
    """Run (or continue) a turn inline as the run's user."""
    run = env["ai.run"].browse(run_id)
    outcome = Agent(env.registry, run.user_id.id, {"lang": "en_US"}, run_id, cursor=env.cr).run()
    env.invalidate_all()
    return outcome


def bus(env, kind):
    return [row["message"]["payload"] for row in env.cr.precommit.data.get("sys.bus", [])
            if row["message"]["type"] == f"ai.chat/{kind}"]  # fmt: skip


def with_id(step, record):
    return {**step, "arguments": {**step["arguments"], "ids": [record.id]}}


def test_a_turn_reads_proposes_and_writes_after_approval(env, acme):
    demo = env.ref("base.user_demo")
    provider = scripted(env, READ, with_id(RENAME, acme), "Done: Acme's email is changed.")
    chat = env["ai.chat"].with_user(demo).create({})
    run_id = chat.send("Change Acme's email to sales@acme.example")["run_id"]
    assert turn(env, run_id) == "waiting"
    run = env["ai.run"].browse(run_id)
    [action] = env["ai.action"].search([("run_id", "=", run_id)])
    assert action.state == "pending" and action.user_id == demo
    assert action.summary == ("Change 1 Contact record(s):\n"
                              "Acme: Email: info@acme.example → sales@acme.example")  # fmt: skip
    assert acme.email == "info@acme.example"  # nothing changed yet
    assert bus(env, "action")[-1]["action_ids"] == [action.id]
    # the read ran as the user and its result went back to the model
    second = provider._client().requests[1]
    [result] = second.messages[-1].tool_results
    assert '"Acme"' in result.content and "info@acme.example" in result.content

    jobs = env["sys.job"].search([("model", "=", "ai.run"), ("method", "=", "_job_turn")])
    action.with_user(demo).approve()
    queued = env["sys.job"].search([("model", "=", "ai.run"), ("method", "=", "_job_turn")])
    assert len(queued) == len(jobs) + 1 and (queued - jobs).user_id == demo
    assert turn(env, run_id) == "done"
    assert acme.email == "sales@acme.example"
    assert acme.write_uid == demo  # written as the user
    assert action.state == "done" and '"updated"' in action.result
    [event] = env["sys.audit"].search([("event", "=", "ai")])
    assert event.user_id == demo and event.values["via"] == "ai"
    assert event.values["tool"] == "update_records" and "sales@acme" in event.description
    last = provider._client().requests[-1]
    assert [r.name for r in last.messages[-1].tool_results] == ["update_records"]
    assert run.outcome == "done" and run.steps == 3
    assert [c["tool"] for c in run.tool_calls] == [
        "search_records",
        "update_records",
        "update_records",
    ]  # proposed, then run
    assert run.tokens > 0 and run.duration >= 0
    answers = chat.message_ids.filtered(lambda m: m.role == "assistant")
    assert answers[-1].content == "Done: Acme's email is changed."
    assert bus(env, "done")[-1]["outcome"] == "done"
    assert "".join(p["text"] for p in bus(env, "delta")).endswith("email is changed.")


def test_a_declined_write_changes_nothing(env, acme):
    demo = env.ref("base.user_demo")
    provider = scripted(env, with_id(RENAME, acme), "Understood, I left it.")
    chat = env["ai.chat"].with_user(demo).create({})
    run_id = chat.send("Change Acme's email")["run_id"]
    assert turn(env, run_id) == "waiting"
    action = env["ai.action"].search([("run_id", "=", run_id)])
    action.with_user(demo).decline()
    assert turn(env, run_id) == "done"
    assert acme.email == "info@acme.example"
    assert action.state == "declined" and action.result == DECLINED
    [result] = provider._client().requests[-1].messages[-1].tool_results
    assert result.is_error and result.content == DECLINED
    assert not env["sys.audit"].search([("event", "=", "ai")])


def test_only_the_user_decides(env, acme):
    demo, admin = env.ref("base.user_demo"), env.ref("base.user_admin")
    scripted(env, with_id(RENAME, acme), "ok")
    run_id = env["ai.chat"].with_user(demo).create({}).send("change it")["run_id"]
    turn(env, run_id)
    action = env["ai.action"].search([("run_id", "=", run_id)])
    with pytest.raises(AccessError):
        action.with_user(admin).approve()
    assert action.state == "pending"


def test_tools_have_the_users_rights_only(env):
    admin = env.ref("base.user_admin")
    plain = env["auth.user"].create({"name": "Plain", "login": "plain",
                                     "group_ids": [env.ref("base.group_user").id]})  # fmt: skip
    provider = scripted(
        env,
        {
            "tool": "search_records",
            "arguments": {"model": "auth.user", "fields": ["password_hash"]},
        },
        {"tool": "search_records", "arguments": {"model": "sys.config"}},
        {
            "tool": "update_records",
            "arguments": {  # readable, not writable
                "model": "auth.user",
                "ids": [admin.id],
                "values": {"email": "evil@example.com"},
            },
        },
        {"tool": "no_such_tool", "arguments": {}},
        "I cannot do that.",
    )
    run_id = env["ai.chat"].with_user(plain).create({}).send("try everything")["run_id"]
    outcome = turn(env, run_id)
    requests = provider._client().requests
    errors = [r.content for req in requests[1:] for r in req.messages[-1].tool_results]
    assert "password_hash" in errors[0] or "not allowed" in errors[0].lower()
    assert "not allowed" in errors[1].lower() or "access" in errors[1].lower()
    assert outcome == "done"  # the change is refused when proposed: no action waits
    assert not env["ai.action"].search([("run_id", "=", run_id)])
    assert "not allowed" in errors[2].lower()
    assert admin.email != "evil@example.com"
    assert any("Unknown tool" in r.content for req in requests for m in req.messages
               for r in m.tool_results)  # fmt: skip


def test_a_new_question_drops_pending_actions(env, acme):
    demo = env.ref("base.user_demo")
    provider = scripted(env, with_id(RENAME, acme), "Fine, something else then.")
    chat = env["ai.chat"].with_user(demo).create({})
    first = chat.send("change it")["run_id"]
    turn(env, first)
    action = env["ai.action"].search([("run_id", "=", first)])
    second = chat.send("Never mind, what time is it?")["run_id"]
    assert env["ai.run"].browse(first).outcome == "cancelled"
    assert action.state == "declined"
    assert turn(env, second) == "done"
    messages = provider._client().requests[-1].messages
    [dropped] = messages[-2].tool_results  # the unanswered call is closed for the model
    assert dropped.is_error and "moved on" in dropped.content
    assert acme.email == "info@acme.example"


def test_limits_stop_a_turn(env, acme):
    demo = env.ref("base.user_demo")
    scripted(env, {"tools": [READ, READ]}, READ, "never reached")
    env["sys.config"].set_param("ai.max_tool_calls", "1")
    chat = env["ai.chat"].with_user(demo).create({})
    run_id = chat.send("loop")["run_id"]
    assert turn(env, run_id) == "limit"
    assert "limit of tool calls" in chat.message_ids[-1].content
    env["sys.config"].set_param("ai.max_tool_calls", "30")
    env["sys.config"].set_param("ai.max_steps", "1")
    run_id = chat.send("again")["run_id"]
    assert turn(env, run_id) == "limit"
    assert "limit of steps or time" in chat.message_ids[-1].content


def test_a_provider_error_ends_the_run(env):
    demo = env.ref("base.user_demo")
    scripted(env)  # an empty script: the scripted provider fails
    chat = env["ai.chat"].with_user(demo).create({})
    run_id = chat.send("hello")["run_id"]
    assert turn(env, run_id) == "error"
    run = env["ai.run"].browse(run_id)
    assert "no answer left" in run.error
    assert bus(env, "done")[-1] == {"run_id": run_id, "chat_id": chat.id, "outcome": "error",
                                    "error": "fake: the script has no answer left", "changed": []}  # fmt: skip
    # the chat is free again
    run_id = chat.send("hello again")["run_id"]
    assert env["ai.run"].browse(run_id).outcome == "running"


def test_one_turn_at_a_time(env):
    demo = env.ref("base.user_demo")
    scripted(env, "hi")
    chat = env["ai.chat"].with_user(demo).create({})
    chat.send("hello")
    with pytest.raises(Exception, match="still answering"):
        chat.send("hello?")


def test_an_approval_reaches_the_users_devices(env, acme, monkeypatch):
    """P21.6: a turn that waits tells the devices of its user, unless they decided already."""
    from modora.tests import run_jobs
    from modora.tools import webpush

    told = []
    monkeypatch.setattr(webpush, "send", lambda _to, message, **_options: told.append(message))
    demo = env.ref("base.user_demo")
    session, _token = env["sys.session"]._open(demo.id)
    keys = {
        "p256dh": "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
        "auth": "BTBZMqHH6r4Tts7J_aSIgg",
    }
    env["mail.device"].with_user(demo).with_context(session_id=session.id).register(
        {"endpoint": "https://web.push.apple.com/x", "keys": keys}, "Phone"
    )
    scripted(env, with_id(RENAME, acme), "Done.", with_id(RENAME, acme))
    chat = env["ai.chat"].with_user(demo).create({})
    jobs = env["sys.job"].search([("method", "=", "_push")])
    run_id = chat.send("Change Acme's email")["run_id"]
    env["sys.job"].search([("model", "=", "ai.run")]).unlink()  # the turn runs here, inline
    assert turn(env, run_id) == "waiting"
    [job] = env["sys.job"].search([("method", "=", "_push")]) - jobs
    assert job.model == "ai.action"
    run_jobs(env)
    assert len(told) == 1 and b"waits for your approval" in told[0] and b"sales@acme" in told[0]
    env["ai.action"].search([("run_id", "=", run_id)])._push([demo.id])
    assert len(told) == 2  # still waiting
    env["ai.action"].search([("run_id", "=", run_id)]).write({"state": "declined"})
    env["ai.action"].search([("run_id", "=", run_id)])._push([demo.id])
    assert len(told) == 2
