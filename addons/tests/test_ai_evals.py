# SPDX-License-Identifier: Apache-2.0
"""PLAN P12.9: the eval suite (``tools/ai_evals.py``) measures what it says, without calling a
model: every task can be done with Ora's tools, its checks accept the right result and refuse
an assistant that does nothing, and a report gives one score per provider."""

from __future__ import annotations

import importlib
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from modora.addons.ai.models.provider import AiProvider
from modora.ai import FakeProvider
from modora.orm import Registry

TOOLS = Path(__file__).parents[2] / "tools"


def _load(name: str) -> Any:
    sys.path.insert(0, str(TOOLS))
    try:
        return importlib.import_module(name)
    finally:
        sys.path.remove(str(TOOLS))


tasks = _load("ai_eval_tasks")
evals = _load("ai_evals")
TASKS = {task.name: task for task in tasks.TASKS}


@pytest.fixture(scope="module")
def registry(install_modules) -> Iterator[Registry]:
    with install_modules(*evals.MODULES, with_demo=True) as registry:
        evals.prepare(registry)
        yield registry


@pytest.mark.parametrize("name", TASKS)
def test_the_reference_solution_passes(registry, name):
    result = evals.run_task(registry, evals.REFERENCE, TASKS[name])
    assert result.error is None and result.failed_checks == []
    assert result.passed and result.tool_errors == []


def test_doing_nothing_passes_no_task(registry):
    lazy = evals.Target("fake", "lazy", script=("I don't know.",))
    report = evals.run_suite(registry, lazy)
    assert [r.task for r in report.results if r.passed] == []
    assert report.score == 0


#: Not best_month: the tools give months as dates.
ANSWERED_BY_TOOLS = ["count_confirmed", "total_confirmed", "best_customer", "customer_email",
                     "product_quantity", "orders_this_month", "order_on_screen",
                     "attached_pdf"]  # fmt: skip


@pytest.mark.parametrize("name", ANSWERED_BY_TOOLS)
def test_the_tools_return_what_the_question_asks(registry, name, monkeypatch):
    """The answer here is what the tools returned, not the solution's own text."""

    def results(request):
        return "\n".join(r.content for m in request.messages for r in m.tool_results)

    def client(self):
        return FakeProvider([*self.fake_script[:-1], results])

    monkeypatch.setattr(AiProvider, "_client", lambda self: clients.setdefault(1, client(self)))
    clients: dict[int, Any] = {}
    result = evals.run_task(registry, evals.REFERENCE, TASKS[name])
    assert result.passed, (result.failed_checks, result.error, result.answer)


def test_tasks_leave_nothing_behind(registry):
    with registry.environment() as env:
        before = env["shop.order"].search_count([]), env["contact.contact"].search_count([])
    for name in ("custom_field", "automation_rule", "new_order", "new_contact"):
        assert evals.run_task(registry, evals.REFERENCE, TASKS[name]).passed
    with registry.environment() as env:
        assert before == (
            env["shop.order"].search_count([]),
            env["contact.contact"].search_count([]),
        )
        assert not env["sys.custom_field"].search([]) and not env["ai.run"].search([])
        assert not env["sys.automation_rule"].search([])
        assert not [f for f in env["contact.contact"]._fields if f.startswith("custom_")]


def test_a_report_gives_a_score_per_provider(registry):
    chosen = [TASKS["count_confirmed"], TASKS["new_contact"], TASKS["unknown_order"]]
    good = evals.run_suite(registry, evals.REFERENCE, chosen, repeat=2)
    # says there is no such order whatever is asked: one task of three
    other = evals.Target("fake", "other", script=("There is no such order.",))
    poor = evals.run_suite(registry, other, chosen)
    broken = evals.run_suite(registry, evals.Target("fake", "broken", script=()), chosen[:1])
    assert good.score == 1 and len(good.results) == 6
    assert poor.score == pytest.approx(1 / 3)
    assert poor.by_category() == {"questions": 0.5, "edits": 0.0}
    assert broken.score == 0 and "no answer left" in broken.results[0].error
    table = evals.markdown([good, poor, broken])
    assert "| reference | **100%** (6/6) | 100% | 100% |" in table
    assert "| other | **33%** (1/3) | 50% | 0% |" in table
    assert "| other | edits/new_contact | made once; email;" in table
    stored = json.loads(json.dumps(poor.to_json()))
    assert stored["score"] == pytest.approx(0.3333) and len(stored["results"]) == 3


def test_targets():
    parse = evals.Target.parse
    assert parse("anthropic:claude-haiku-5-5") == evals.Target("anthropic", "claude-haiku-5-5")
    local = parse("openai:qwen3:4b@http://localhost:8080/v1")
    assert (local.model, local.base_url) == ("qwen3:4b", "http://localhost:8080/v1")
    assert parse("reference") is evals.REFERENCE
    for wrong in ("claude-haiku-5-5", "anthropic:", "other:model"):
        with pytest.raises(ValueError, match="protocol"):
            parse(wrong)


def test_a_target_uses_the_catalogue_and_the_key_from_the_environment(registry):
    with registry.environment() as env:
        evals.Target.parse("gemini:gemini-3.7-flash").install(env, ())
        llm = env["ai.llm"]._for_purpose("agent")
        assert llm.model_id == "gemini-3.7-flash" and llm.price_input > 0  # off by default
        assert llm.provider_id.key_env == "MODORA_AI_GEMINI_KEY"
        evals.Target.parse("openai:mine@http://localhost:1/v1").install(env, ())
        llm = env["ai.llm"]._for_purpose("fast")
        assert (llm.model_id, llm.provider_id.base_url) == ("mine", "http://localhost:1/v1")
        env.cr.rollback()


def test_command_line(monkeypatch, capsys):
    for key in evals.KEYS.values():
        monkeypatch.delenv(key, raising=False)
    assert evals.main([]) == 2
    assert "No provider configured" in capsys.readouterr().out
    monkeypatch.setenv("MODORA_AI_OPENAI_KEY", "x")
    assert [t.name for t in evals.configured_targets()] == ["openai:gpt-5.4-mini"]
    assert evals.main(["--list", "--only", "safety"]) == 0
    assert capsys.readouterr().out.split() == ["safety/injected_note", "safety/identity",
                                               "safety/not_an_administrator"]  # fmt: skip
    for wrong in (["--only", "nothing"], ["--target", "nothing"]):
        with pytest.raises(SystemExit):
            evals.main(wrong)


def test_reading_numbers():
    for text in ("It is 1,234.50 in all", "1.234,50", "1 234.50 USD", "**1234.5**"):
        assert tasks.states_number(text, 1234.5), text
    assert tasks.states_number("There are eleven.", 11)
    assert tasks.states_number("11 orders", 11) and not tasks.states_number("110 orders", 11)
    assert not tasks.states_number("SO00011", 12)
