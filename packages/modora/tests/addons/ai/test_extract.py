# SPDX-License-Identifier: Apache-2.0
"""P12.7: Ora in automation rules (classify, fill fields, summarise) and
``records.ai_extract`` for code: batches, checked answers, the run-as user's rights, budgets
and recorded usage."""

from __future__ import annotations

import json
import textwrap
from pathlib import Path

import msgspec
import pytest

import modora.addons
from modora.addons.ai.models.provider import AiProvider
from modora.ai import FakeProvider, Message, Request, Usage
from modora.ai.types import Response
from modora.data import Command
from modora.exceptions import AccessError, UserError, ValidationError
from modora.modules.discovery import forget_addons
from modora.orm import Environment
from modora.tests import assert_query_count, run_jobs
from modora.tools.html import html_to_text

ADDON = {
    "__manifest__.py": """\
        {"name": "AI automation test", "version": "0.1.0", "depends": ["ai"],
         "data": ["security/sys.access.csv"]}
    """,
    "__init__.py": "from . import models\n",
    "models.py": """\
        from modora import fields, models


        class Mail(models.Model):
            _name = "aiauto.mail"
            _inherit = ["mail.thread"]
            _description = "Incoming email"

            subject = fields.Char(required=True)
            body = fields.Text()
            category = fields.Selection([("order", "Order"), ("complaint", "Complaint"),
                                         ("question", "Question"), ("spam", "Spam")])
            urgent = fields.Boolean()
            amount = fields.Float()
            due = fields.Date()
            summary = fields.Text()
            internal = fields.Char(ai=False)
    """,
    "security/sys.access.csv": """\
        id,name,model,group_id,operations,domain
        access_mail_user,Mails,aiauto.mail,base.group_user,crud,
    """,
}
WORDS = {"buy": "order", "broken": "complaint", "how": "question", "win": "spam"}


@pytest.fixture(scope="module")
def addons(tmp_path_factory):
    folder: Path = tmp_path_factory.mktemp("ai_auto_addons")
    for relative, content in ADDON.items():
        target = folder / "aiauto" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(textwrap.dedent(content), encoding="utf-8")
    path = list(modora.addons.__path__)
    yield folder
    modora.addons.__path__[:] = path  # type: ignore[index]
    forget_addons(["aiauto"])


@pytest.fixture(scope="module")
def registry(install_modules, addons):
    with install_modules("aiauto", with_demo=True, addons_path=[addons]) as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.rollback()
        cr.close()


def _records(request: Request) -> list[dict]:
    text = request.messages[-1].text
    return [json.loads(line) for line in text.split("Records (JSON lines):\n", 1)[1].splitlines()]


def classify(request: Request) -> Response:
    """A model that sorts emails by a keyword of their subject."""
    results = []
    for record in _records(request):
        words = record.get("subject", "").lower().split()
        category = next((WORDS[w] for w in words if w in WORDS), "question")
        results.append({"id": record["id"], "category": category})
    text = json.dumps({"results": results})
    return Response(Message.assistant(text), "end", Usage(input_tokens=40 * len(results),
                    output_tokens=8 * len(results)), "fake", {"results": results})  # fmt: skip


@pytest.fixture
def model(env, monkeypatch):
    """A scripted model chosen for fast work; ``model.fake.script`` holds its answers."""
    fake = FakeProvider([classify], repeat_last=True)
    monkeypatch.setattr(AiProvider, "_client", lambda self: fake)
    provider = env["ai.provider"].create({"name": "Scripted", "kind": "fake"})
    llm = env["ai.llm"].create({"name": "Fast", "model_id": "fake-fast", "kind": "fake",
                                "provider_id": provider.id, "price_input": 1.0,
                                "price_output": 2.0})  # fmt: skip
    env["sys.config"].set_param("ai.llm_fast", str(llm.id))
    llm.fake = fake  # type: ignore[attr-defined]
    return llm


def _demo(env):
    return env.ref("base.user_demo")


def _rule(env, action, **values):
    return env["sys.automation_rule"].create({
        "name": "Sort mail", "model": "aiauto.mail", "trigger": "create",
        "action_ids": [Command.create({"kind": "ai", "ai_user_id": _demo(env).id, **action})],
        **values,
    })  # fmt: skip


def test_a_rule_sorts_1000_incoming_emails_in_batches(env, model):
    rule = _rule(env, {"ai_task": "classify", "ai_targets": "category",
                       "ai_sources": "subject, body", "ai_batch_size": 25}, batch_size=500)  # fmt: skip
    subjects = ["I want to buy chairs", "Chair arrived broken", "How do I return it",
                "You win a prize"]  # fmt: skip
    mails = env["aiauto.mail"].create(
        [{"subject": f"{subjects[i % 4]} #{i}", "body": "Hello"} for i in range(1000)]
    )
    run_jobs(env, limit=50)
    assert [m.category for m in mails[:4]] == ["order", "complaint", "question", "spam"]
    assert sorted(set(mails.mapped("category"))) == ["complaint", "order", "question", "spam"]
    counts = {c: len(mails.filtered(lambda m, c=c: m.category == c)) for c in WORDS.values()}
    assert counts == {"order": 250, "complaint": 250, "question": 250, "spam": 250}
    # two jobs of 500 records, 20 calls of 25 records each
    rule.invalidate_recordset()
    assert [(r.state, r.record_count) for r in rule.run_ids.sorted("id")] == [("done", 500)] * 2
    assert len(model.fake.requests) == 40
    assert {len(_records(request)) for request in model.fake.requests} == {25}
    # usage: one run per call, as the rule's user, with tokens and cost
    runs = env["ai.run"].search([("purpose", "=", "automation")])
    assert len(runs) == 40 and set(runs.mapped("user_id")) == {_demo(env)}
    assert set(runs.mapped("outcome")) == {"done"}
    assert sum(runs.mapped("input_tokens")) == 40_000 and sum(runs.mapped("output_tokens")) == 8_000
    assert round(sum(runs.mapped("cost")), 6) == round(40_000 / 1e6 * 1.0 + 8_000 / 1e6 * 2.0, 6)
    # the request carries the instructions, the fields read and the schema of the answer
    request = model.fake.requests[0]
    assert request.messages[0].text.startswith("Choose the category of each record.")
    item = request.output_schema["properties"]["results"]["items"]
    assert item["properties"]["category"]["enum"] == ["order", "complaint", "question", "spam"]


def test_one_job_writes_once_per_class(env, model):
    _rule(env, {"ai_task": "classify", "ai_targets": "category", "ai_sources": "subject",
                "ai_batch_size": 100})  # fmt: skip
    env["aiauto.mail"].create([{"subject": f"buy {i}"} for i in range(100)]
                              + [{"subject": f"win {i}"} for i in range(100)])  # fmt: skip
    env.flush_all()
    with assert_query_count(env, 60, exact=False):  # not one per record
        run_jobs(env)
    assert len(model.fake.requests) == 2


def test_ai_extract_for_code(env, model):
    class Answer(msgspec.Struct):
        urgent: bool
        amount: float | None = None

    def extract(request: Request) -> str:
        results = [{"id": r["id"], "urgent": "asap" in r.get("body", ""), "amount": 12.5}
                   for r in _records(request)]  # fmt: skip
        results[-1]["amount"] = "a lot"  # not a number: refused
        return json.dumps({"results": results})

    model.fake.script[:] = [extract]
    mails = env["aiauto.mail"].create([{"subject": "A", "body": "asap please"},
                                       {"subject": "B", "body": "whenever"}])  # fmt: skip
    demo = mails.with_user(_demo(env).id)
    answers = demo.ai_extract(Answer, ["subject", "body"], instructions="Is it urgent?")
    assert answers == {mails[0].id: {"urgent": True, "amount": 12.5}, mails[1].id: None}
    assert model.fake.requests[-1].messages[0].text.startswith("Is it urgent?")
    with pytest.raises(AccessError, match="not available to the assistant"):
        demo.ai_extract(Answer, ["internal"])
    # a budget used up before any answer
    env["ai.budget"].create({"user_id": _demo(env).id, "period": "day", "max_tokens": 1})
    with pytest.raises(UserError, match="budget"):
        demo.ai_extract(Answer, ["subject"])


def test_fill_fields_and_summarise(env, model):
    def fill(request: Request) -> str:
        records = _records(request)
        if "summary" in json.dumps(request.output_schema):
            return json.dumps({"results": [{"id": r["id"], "summary": f"About {r['subject']}."}
                                           for r in records]})  # fmt: skip
        return json.dumps({"results": [
            {"id": records[0]["id"], "amount": 120.0, "due": "2027-03-14", "urgent": None},
            {"id": records[1]["id"], "amount": 5, "due": "14/03/2027", "urgent": True},
        ]})  # fmt: skip

    model.fake.script[:] = [fill]
    rule = _rule(env, {"ai_task": "extract", "ai_targets": "amount, due, urgent",
                       "ai_sources": "body", "sequence": 1})  # fmt: skip
    rule.write({"action_ids": [Command.create({
        "kind": "ai", "ai_task": "summarise", "ai_sources": "subject",
        "ai_user_id": _demo(env).id, "sequence": 2})]})  # fmt: skip
    good, bad = env["aiauto.mail"].create([{"subject": "Invoice", "body": "120 EUR by March 14"},
                                           {"subject": "Odd", "body": "?"}])  # fmt: skip
    run_jobs(env)
    assert (good.amount, str(good.due), good.urgent) == (120.0, "2027-03-14", False)
    assert (bad.amount, bad.due) == (0.0, None)  # an invalid date: nothing written
    [run] = rule.run_ids
    assert run.state == "partial" and "no valid answer for 1 record" in run.error
    assert "is not a date" in run.error
    note = env["mail.message"].search([("res_model", "=", "aiauto.mail"),
                                       ("res_id", "=", good.id)], order="id desc", limit=1)  # fmt: skip
    assert html_to_text(note.body) == "About Invoice." and note.author_id == _demo(env)


def test_a_budget_stops_the_rule_part_way(env, model):
    _rule(env, {"ai_task": "classify", "ai_targets": "category", "ai_sources": "subject",
                "ai_batch_size": 10}, batch_size=100)  # fmt: skip
    # each call of 10 records uses 480 tokens: the third call is refused
    env["ai.budget"].create({"user_id": _demo(env).id, "period": "day", "max_tokens": 900})
    mails = env["aiauto.mail"].create([{"subject": f"buy {i}"} for i in range(50)])
    run_jobs(env)
    done = mails.filtered("category")
    assert len(done) == 20 and len(model.fake.requests) == 2
    [run] = env["sys.automation_run"].search([])
    assert run.state == "partial" and "Ora stopped with 30 record(s) left" in run.error
    assert "AI budget for today is used up" in run.error
    assert env["ai.run"].search_count([("purpose", "=", "automation")]) == 2  # kept


def test_the_rule_runs_with_its_users_rights(env, model):
    nobody = env["auth.user"].create({"name": "Portal-ish", "login": "nobody",
                                      "group_ids": [Command.set([])]})  # fmt: skip
    rule = _rule(env, {"ai_task": "classify", "ai_targets": "category", "ai_sources": "subject",
                       "ai_user_id": nobody.id})  # fmt: skip
    env["aiauto.mail"].create({"subject": "buy"})
    run_jobs(env)
    [run] = rule.run_ids
    assert run.state == "partial" and "may read none of these records" in run.error
    assert not model.fake.requests


def test_actions_are_checked_when_saved(env, model):
    for action, message in [
        ({"ai_task": "classify", "ai_targets": "subject"}, "selection or boolean"),
        ({"ai_task": "classify", "ai_targets": "category, urgent"}, "exactly one field"),
        ({"ai_task": "extract", "ai_targets": ""}, "Name the fields"),
        ({"ai_task": "extract", "ai_targets": "create_uid"}, "cannot fill many2one"),
        (
            {"ai_task": "classify", "ai_targets": "category", "ai_sources": "internal"},
            "not available to the assistant",
        ),
        ({"ai_task": "classify", "ai_targets": "category", "ai_batch_size": 0}, "1 to 200"),
    ]:
        with env.cr.savepoint(), pytest.raises(ValidationError, match=message):
            _rule(env, action)
