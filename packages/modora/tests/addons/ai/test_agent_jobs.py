# SPDX-License-Identifier: Apache-2.0
"""P12.4 done-when: a scripted turn run by a job worker reads, proposes a write and runs it
after approval, with no database transaction open while the model works; a declined write
changes nothing. Real commits: this module has a database of its own."""

from __future__ import annotations

import weakref

import pytest
import sqlalchemy as sa

from modora.addons.ai import tools as tools_module
from modora.addons.ai.models.provider import AiProvider
from modora.addons.ai.models.run import AiRun
from modora.ai import FakeProvider, Message, ToolCall
from modora.db import cursor as cursor_module
from modora.jobs import CONFLICT_RETRIES, JobRunner
from modora.modules import Registries
from modora.orm import Environment


@pytest.fixture(scope="module")
def registry(install_modules):
    with install_modules("ai", "contact", with_demo=True) as registry:
        yield registry


@pytest.fixture
def cursors(monkeypatch):
    """Every cursor opened during the test (to inspect their transactions)."""
    opened: weakref.WeakSet = weakref.WeakSet()
    original = cursor_module.Cursor.__init__

    def init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        opened.add(self)

    monkeypatch.setattr(cursor_module.Cursor, "__init__", init)
    return opened


def in_transaction(cr) -> bool:
    """Whether the database connection of ``cr`` is inside a transaction right now."""
    if cr._conn.closed:  # given back: cr.outside()
        return False
    connection = cr._conn.connection.dbapi_connection
    if cr.dialect == "sqlite":
        return bool(connection.in_transaction)
    from psycopg.pq import TransactionStatus

    return connection.info.transaction_status != TransactionStatus.IDLE


@pytest.fixture
def model(monkeypatch, cursors, registry):
    """A scripted model that notes, at each call, whether any connection holds a
    transaction."""
    seen: list[bool] = []
    script: list = []

    def answer(step):
        def call(request):
            seen.append(any(in_transaction(cr) for cr in list(cursors) if not cr.closed))
            with registry.cursor() as probe:  # the check sees a transaction when there is one
                probe.execute(sa.select(sa.literal(1)))
                assert in_transaction(probe)
            return step(request) if callable(step) else step

        return call

    fake = FakeProvider()
    monkeypatch.setattr(AiProvider, "_client", lambda self: fake)

    def load(*steps):
        fake.script[:] = [answer(step) for step in steps]
        script[:] = steps

    return fake, seen, load


@pytest.fixture
def runner(registry):
    registries = Registries()
    runner = JobRunner(registries, [registry.database])
    runner.run_pending()  # the scheduled actions due at install
    yield runner
    registries.close()


def setup(registry, email):
    with registry.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        provider = env["ai.provider"].create({"name": "Scripted", "kind": "fake"})
        llm = env["ai.llm"].create({"name": "Scripted", "model_id": "fake-1", "kind": "fake",
                                    "provider_id": provider.id})  # fmt: skip
        env["sys.config"].set_param("ai.llm_agent", str(llm.id))
        contact = env["contact.contact"].create({"name": "Acme", "email": email})
        return contact.id, env.ref("base.user_demo").id


def as_user(registry, uid):
    cr = registry.cursor()
    return cr, Environment(cr, uid, {"lang": "en_US"})


def calls(contact_id):
    read = ToolCall("c1", "search_records", {"model": "contact.contact",
                                             "domain": [["id", "=", contact_id]],
                                             "fields": ["email"]})  # fmt: skip
    write = ToolCall("c2", "update_records", {"model": "contact.contact", "ids": [contact_id],
                                              "values": {"email": "new@acme.example"}})  # fmt: skip
    return read, write


@pytest.mark.parametrize("decision", ["approve", "decline"])
def test_a_turn_holds_no_transaction_while_the_model_works(registry, runner, model, decision):
    fake, seen, load = model
    contact_id, demo = setup(registry, f"{decision}@acme.example")
    read, write = calls(contact_id)
    load(Message.assistant(read), Message.assistant(write), "All done.")

    cr, env = as_user(registry, demo)
    with cr:
        run_id = env["ai.chat"].create({}).send("Update Acme's email")["run_id"]
    assert runner.run_pending() == 1
    with registry.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        run = env["ai.run"].browse(run_id)
        assert run.outcome == "waiting" and run.steps == 2
        [action] = env["ai.action"].search([("run_id", "=", run_id)])
        assert action.state == "pending"
        action_id = action.id

    cr, env = as_user(registry, demo)
    with cr:
        getattr(env["ai.action"].browse(action_id), decision)()
    assert runner.run_pending() == 1

    assert seen == [False, False, False]  # three model calls, no transaction open in any
    with registry.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        run = env["ai.run"].browse(run_id)
        contact = env["contact.contact"].browse(contact_id)
        assert run.outcome == "done" and run.steps == 3
        if decision == "approve":
            assert contact.email == "new@acme.example"
            assert contact.write_uid.id == demo
            assert env["sys.audit"].search_count([("event", "=", "ai"), ("user_id", "=", demo)])
        else:
            assert contact.email == "decline@acme.example"  # a declined write changes nothing
        jobs = env["sys.job"].search([("model", "=", "ai.run"), ("record_ids", "!=", False)])
        assert set(jobs.mapped("state")) == {"done"}
    request = fake.requests[-1]
    [result] = request.messages[-1].tool_results
    assert result.is_error == (decision == "decline")


def conflict(monkeypatch, registry, owner, name, statement, times=1):
    """Let another transaction write between what a step reads and what it writes, the first
    ``times`` times ``owner.name`` is called with a cursor's environment or records."""
    original = getattr(owner, name)
    called: list[str] = []

    def wrapper(target, *args, **kwargs):
        called.append(name)
        if len(called) <= times:
            env = getattr(target, "env", target)
            env.cr.execute(sa.select(sa.func.count()).select_from(statement.table))
            with registry.cursor() as other:
                other.execute(statement)
        return original(target, *args, **kwargs)

    monkeypatch.setattr(owner, name, wrapper)
    monkeypatch.setattr("modora.addons.ai.agent.time.sleep", lambda _seconds: None)
    return called


def test_a_step_that_meets_another_write_runs_again(registry, runner, model, monkeypatch):
    """Storing an answer is tried again; the model, already paid for, is not asked again."""
    _, seen, load = model
    _, demo = setup(registry, "step@acme.example")
    load("Hello.")
    cr, env = as_user(registry, demo)
    with cr:
        run_id = env["ai.chat"].create({}).send("Hi")["run_id"]
    table = registry["ai.run"]._sa_table
    called = conflict(monkeypatch, registry, AiRun, "_add_usage",
                      sa.update(table).where(table.c.id == run_id).values(purpose="other"))  # fmt: skip
    assert runner.run_pending() == 1

    assert len(called) == 3 and len(seen) == 1  # the time and the usage, one of them twice
    with registry.cursor() as cr:
        run = Environment(cr, 1, {}, su=True)["ai.run"].browse(run_id)
        assert (run.outcome, run.steps) == ("done", 1) and not run.error
        assert run.purpose == "other"  # what the other transaction wrote is kept
        answers = run.chat_id.message_ids.filtered(lambda m: m.role == "assistant")
        assert answers.mapped("content") == ["Hello."]


@pytest.mark.parametrize("times", [1, 100])
def test_a_tool_that_meets_another_write_runs_again(registry, runner, model, monkeypatch, times):
    """An approved change is made once; the model is told when it could not be made at all."""
    fake, _, load = model
    contact_id, demo = setup(registry, "tool@acme.example")
    load(Message.assistant(calls(contact_id)[1]), "All done.")
    cr, env = as_user(registry, demo)
    with cr:
        run_id = env["ai.chat"].create({}).send("Update Acme's email")["run_id"]
    assert runner.run_pending() == 1
    cr, env = as_user(registry, demo)
    with cr:
        env["ai.action"].search([("run_id", "=", run_id)]).approve()
    table = registry["contact.contact"]._sa_table
    called = conflict(monkeypatch, registry, tools_module, "call",
                      sa.update(table).where(table.c.id == contact_id).values(phone="123"), times)  # fmt: skip
    assert runner.run_pending() == 1

    assert len(called) == (2 if times == 1 else 1 + CONFLICT_RETRIES)
    with registry.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        run = env["ai.run"].browse(run_id)
        contact = env["contact.contact"].browse(contact_id)
        assert run.outcome == "done" and contact.phone == "123"
        assert len(run.tool_calls) == 2  # proposed, then run: logged once
        [action] = env["ai.action"].search([("run_id", "=", run_id)])
        assert (action.state, contact.email) == (
            ("done", "new@acme.example") if times == 1 else ("failed", "tool@acme.example"))  # fmt: skip
    [result] = fake.requests[-1].messages[-1].tool_results
    assert result.is_error == (times != 1)
