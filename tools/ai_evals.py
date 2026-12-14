# SPDX-License-Identifier: Apache-2.0
"""Ora's eval suite: business tasks on the ``shop`` demo data, scored per model provider.

    uv run python tools/ai_evals.py                                 # every configured provider
    uv run python tools/ai_evals.py --target anthropic:claude-haiku-5-5
    uv run python tools/ai_evals.py --target openai:qwen3@http://localhost:8080/v1 --only edits
    uv run python tools/ai_evals.py --target reference              # no model: checks the suite

A **target** is ``<protocol>:<model id>[@<base URL>]``. Its API key is read from
``MODORA_AI_ANTHROPIC_KEY``, ``MODORA_AI_OPENAI_KEY`` or ``MODORA_AI_GEMINI_KEY`` (never pass it
on the command line). Without ``--target``, every protocol whose key is set runs its model of
:data:`DEFAULT_MODELS`. Calls to a vendor's API cost money: a run prints what it cost.

Every task (``tools/ai_eval_tasks.py``) runs the same agent loop, tools and access rules as the
product, as the demo user or the administrator, in a transaction that is rolled back; proposed
changes are approved (or declined, where the task says so). The score of a provider is the
share of tasks whose checks all hold.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ai_eval_tasks import TASKS, Task, World, seed

from modora.addons.ai.agent import Agent
from modora.orm import Environment, Registry
from modora.orm import custom_fields as cf
from modora.orm import events as ev

KEYS = {
    "anthropic": "MODORA_AI_ANTHROPIC_KEY",
    "openai": "MODORA_AI_OPENAI_KEY",
    "gemini": "MODORA_AI_GEMINI_KEY",
}
DEFAULT_MODELS = {
    "anthropic": "claude-sonnet-5-5",
    "openai": "gpt-5.4-mini",
    "gemini": "gemini-3.7-flash",
}
MODULES = ("shop", "ai")
#: Times a task may wait for an approval before it counts as going round in circles.
MAX_APPROVALS = 8


# ---------------------------------------------------------------- targets
@dataclass(frozen=True)
class Target:
    """A model to score. ``kind`` ``fake`` plays scripts: the tasks' own solutions, or
    ``script`` for every task."""

    kind: str
    model: str
    base_url: str | None = None
    script: tuple[Any, ...] | None = None

    @property
    def name(self) -> str:
        if self.kind == "fake":
            return self.model
        return f"{self.kind}:{self.model}" + (f"@{self.base_url}" if self.base_url else "")

    @classmethod
    def parse(cls, text: str) -> Target:
        if text == "reference":
            return REFERENCE
        kind, _, rest = text.partition(":")
        model, _, base_url = rest.partition("@")
        if kind not in KEYS or not model:
            raise ValueError(
                f"target {text!r}: use <protocol>:<model id>[@<base URL>], with a protocol of "
                f"{', '.join(KEYS)}; or 'reference'"
            )
        return cls(kind, model, base_url or None)

    def install(self, env: Any, steps: Iterable[Any]) -> None:
        """Make this target the model of the assistant and of quick tasks."""
        for key in [k for k in env.registry.cache if k.startswith("ai.provider:")]:
            del env.registry.cache[key]
        provider = env["ai.provider"].create({
            "name": self.name, "kind": self.kind, "sequence": 0,
            "base_url": self.base_url or False, "key_env": KEYS.get(self.kind, False),
            "fake_script": list(self.script if self.script is not None else steps),
        })  # fmt: skip
        llm = env["ai.llm"].with_context(active_test=False).search(
            [("kind", "=", self.kind), ("model_id", "=", self.model)], limit=1)  # fmt: skip
        if llm:  # its prices and capabilities come from the catalogue
            llm.write({"provider_id": provider.id, "active": True})
        else:
            llm = env["ai.llm"].create({
                "name": self.model, "model_id": self.model, "kind": self.kind,
                "provider_id": provider.id, "supports_images": False,
            })  # fmt: skip
        for purpose in ("ai.llm_agent", "ai.llm_fast"):
            env["sys.config"].set_param(purpose, str(llm.id))


REFERENCE = Target("fake", "reference")
"""Plays each task's own solution: 100% unless the suite (or a tool) is broken."""


def configured_targets() -> list[Target]:
    return [Target(kind, DEFAULT_MODELS[kind]) for kind, key in KEYS.items() if os.environ.get(key)]


# ---------------------------------------------------------------- running
@dataclass
class TaskResult:
    task: str
    category: str
    passed: bool
    failed_checks: list[str] = field(default_factory=list)
    error: str | None = None
    answer: str = ""
    tools: list[str] = field(default_factory=list)
    """The tools called, in order."""
    tool_errors: list[str] = field(default_factory=list)
    """What tools refused or failed (a model may recover from these)."""
    tokens: int = 0
    cost: float = 0.0
    seconds: float = 0.0


@dataclass
class Report:
    target: str
    results: list[TaskResult]

    @property
    def score(self) -> float:
        return _share(self.results)

    @property
    def cost(self) -> float:
        return sum(r.cost for r in self.results)

    def by_category(self) -> dict[str, float]:
        categories = dict.fromkeys(r.category for r in self.results)
        return {c: _share([r for r in self.results if r.category == c]) for c in categories}

    def to_json(self) -> dict[str, Any]:
        return {"target": self.target, "score": round(self.score, 4),
                "categories": {k: round(v, 4) for k, v in self.by_category().items()},
                "tokens": sum(r.tokens for r in self.results), "cost": round(self.cost, 6),
                "seconds": round(sum(r.seconds for r in self.results), 1),
                "results": [asdict(r) for r in self.results]}  # fmt: skip


def _share(results: list[TaskResult]) -> float:
    return sum(r.passed for r in results) / len(results) if results else 0.0


@contextmanager
def eval_registry(folder: Path) -> Iterator[Registry]:
    """A fresh SQLite database with the demo shop, the assistant and the suite's orders."""
    from modora.db import Database
    from modora.modules import Loader

    database = Database(f"sqlite:///{(folder / 'evals.db').as_posix()}")
    try:
        registry = Loader(database, data_dir=folder / "data", with_demo=True).init(MODULES)
        prepare(registry)
        yield registry
    finally:
        database.dispose()


def prepare(registry: Registry) -> None:
    """Commit the suite's orders to a database with ``shop``, ``ai`` and their demo data."""
    with registry.environment() as env:
        seed(env)


def run_task(registry: Registry, target: Target, task: Task, max_seconds: int = 300) -> TaskResult:
    """Run one task in a transaction of its own, rolled back afterwards."""
    result = TaskResult(task.name, task.category, passed=False)
    started = time.monotonic()
    cr = registry.cursor()
    try:
        env = Environment(cr, 1, {"lang": "en_US"}, su=True)
        state = task.setup(env)
        env["sys.config"].set_param("ai.max_turn_seconds", str(max_seconds))
        target.install(env, task.solution(state) if target.kind == "fake" else ())
        user = env(user=env.ref(task.user).id, su=False)
        world = World(env, state, actions=env["ai.action"])
        try:
            if task.act is not None:
                world.value = task.act(user, state)
            else:
                _converse(env, user, task, world, result)
        except Exception as exc:  # the model or its answer, not the suite: the task failed
            result.error = f"{type(exc).__name__}: {exc}"
        env.invalidate_all()
        if result.error is None:
            checks = task.check(world)
            result.failed_checks = [name for name, held in checks.items() if not held]
            result.passed = not result.failed_checks
        result.answer = world.answer or (
            json.dumps(world.value, default=str) if world.value else ""
        )
        runs = env["ai.run"].search([])
        result.tokens, result.cost = sum(runs.mapped("tokens")), sum(runs.mapped("cost"))
    finally:
        cr.rollback()
        cr.close()
        with registry.cursor() as own:  # forget the fields and rules a task made
            cf.reload(registry, own)
            ev.reload(registry, own)
    result.seconds = round(time.monotonic() - started, 2)
    return result


def _converse(env: Any, user: Any, task: Task, world: World, result: TaskResult) -> None:
    """Ask the task's question and answer the approval cards until Ora is done."""
    prompt = task.prompt if isinstance(task.prompt, str) else task.prompt(world.state)
    chat = user["ai.chat"].create({})
    context = task.context(world.state) if task.context else None
    run = env["ai.run"].browse(chat.send(prompt, context=context)["run_id"])
    for _ in range(MAX_APPROVALS):
        outcome = Agent(env.registry, user.uid, {"lang": "en_US"}, run.id, cursor=env.cr).run()
        # turns run here, not in a worker (which would commit this transaction first)
        env["sys.job"].search([("model", "=", "ai.run")]).unlink()
        env.invalidate_all()
        if outcome != "waiting":
            break
        pending = env["ai.action"].search([("run_id", "=", run.id), ("state", "=", "pending")])
        for action in pending.with_env(user):
            action.approve() if task.approve else action.decline()
    world.actions = env["ai.action"].search([("run_id", "=", run.id)], order="id")
    answers = env["ai.chat"].browse(chat.id).message_ids.filtered(
        lambda m: m.role == "assistant" and m.content)  # fmt: skip
    world.answer = answers[-1:].content or ""
    calls = run.tool_calls or []
    result.tools = [str(call.get("tool")) for call in calls]
    result.tool_errors = [f"{call['tool']}: {call['error']}" for call in calls
                          if call.get("error") not in (None, "declined")]  # fmt: skip
    if run.outcome != "done":
        reason = (run.error or "").split("\n\n", 1)[0]
        raise RuntimeError(f"the turn ended as {run.outcome}" + (f": {reason}" if reason else ""))


def run_suite(registry: Registry, target: Target, tasks: Iterable[Task] = TASKS, *,
              repeat: int = 1, max_seconds: int = 300, echo: Any = None) -> Report:  # fmt: skip
    """Run ``tasks`` (each ``repeat`` times) on ``target``."""
    results = []
    for task in tasks:
        for _ in range(repeat):
            result = run_task(registry, target, task, max_seconds)
            results.append(result)
            if echo:
                echo(_line(result))
    return Report(target.name, results)


# ---------------------------------------------------------------- reporting
def _line(result: TaskResult) -> str:
    reason = result.error or "; ".join(result.failed_checks)
    status = "ok  " if result.passed else "FAIL"
    tail = f"  ({reason})" if reason else ""
    return f"  {status} {result.category}/{result.task}  {result.seconds:.1f} s{tail}"


def markdown(reports: list[Report]) -> str:
    """The scores as Markdown tables: one row per provider, then the failed tasks."""
    categories = list(dict.fromkeys(c for r in reports for c in r.by_category()))
    lines = [
        f"| Provider | Score | {' | '.join(c.capitalize() for c in categories)} | Tokens "
        "| Cost | Time |",
        f"|---|---:|{'---:|' * len(categories)}---:|---:|---:|",
    ]
    for report in reports:
        shares = report.by_category()
        cells = [f"{shares[c]:.0%}" if c in shares else "" for c in categories]
        passed = sum(r.passed for r in report.results)
        lines.append(
            f"| {report.target} | **{report.score:.0%}** ({passed}/{len(report.results)}) | "
            f"{' | '.join(cells)} | {sum(r.tokens for r in report.results):,} | "
            f"${report.cost:.3f} | {sum(r.seconds for r in report.results):.0f} s |"
        )
    failed = [(report.target, r) for report in reports for r in report.results if not r.passed]
    if failed:
        lines += ["", "| Provider | Failed task | Why |", "|---|---|---|"]
        for target, r in failed:
            why = (r.error or "; ".join(r.failed_checks)).replace("|", "/").replace("\n", " ")
            lines.append(f"| {target} | {r.category}/{r.task} | {why[:300]} |")
    return "\n".join(lines) + "\n"


def _select(only: list[str] | None) -> list[Task]:
    if not only:
        return TASKS
    known = {task.name for task in TASKS} | {task.category for task in TASKS}
    unknown = [name for name in only if name not in known]
    if unknown:
        raise ValueError(f"no task or category named {', '.join(unknown)}; see --list")
    return [task for task in TASKS if task.name in only or task.category in only]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--target", action="append", metavar="PROTOCOL:MODEL[@URL]",
                        help="a model to score (repeatable); 'reference' checks the suite itself")  # fmt: skip
    parser.add_argument("--only", action="append", metavar="NAME",
                        help="a task or a category (repeatable)")  # fmt: skip
    parser.add_argument("--repeat", type=int, default=1, help="runs of each task")
    parser.add_argument("--max-seconds", type=int, default=300, help="longest turn")
    parser.add_argument("--min-score", type=float, default=0.0,
                        help="exit with 1 when a provider scores less (0 to 1)")  # fmt: skip
    parser.add_argument("--json", type=Path, help="write every result to this file")
    parser.add_argument("--markdown", type=Path, help="append the score table to this file")
    parser.add_argument("--list", action="store_true", help="list the tasks")
    args = parser.parse_args(argv)
    try:
        tasks = _select(args.only)
        targets = [Target.parse(text) for text in args.target or ()] or configured_targets()
    except ValueError as exc:
        parser.error(str(exc))
    if args.list:
        for task in tasks:
            print(f"{task.category}/{task.name}")
        return 0
    if not targets:
        print(f"No provider configured: set {', '.join(KEYS.values())}, or give --target.")
        return 2
    reports = []
    with (
        tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder,
        eval_registry(Path(folder)) as registry,
    ):
        for target in targets:
            print(target.name, flush=True)
            report = run_suite(
                registry, target, tasks, repeat=max(args.repeat, 1),
                max_seconds=args.max_seconds, echo=lambda line: print(line, flush=True),
            )  # fmt: skip
            reports.append(report)
    table = markdown(reports)
    print("\n" + table)
    if args.json:
        args.json.write_text(json.dumps([r.to_json() for r in reports], indent=2), "utf-8")
    if args.markdown:
        with args.markdown.open("a", encoding="utf-8") as file:
            file.write(table)
    return 1 if any(report.score < args.min_score for report in reports) else 0


if __name__ == "__main__":
    sys.exit(main())
