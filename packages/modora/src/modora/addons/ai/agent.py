# SPDX-License-Identifier: Apache-2.0
"""The agent loop: one turn of a chat with Ora (ARCHITECTURE §9.8).

A turn runs as a job (``ai.run._job_turn``). It never holds a database transaction while the
model works: each step (load the conversation, run a tool, store an answer, push streamed
text over the bus) opens a cursor, commits and closes it, and the model is called between
steps. A step that conflicts with another transaction is run again, like a request; the model
is not asked again. Tools run as the user, through the same entry point as RPC
(:mod:`modora.addons.ai.tools`).
A tool marked ``confirm`` is not run: it becomes a pending ``ai.action`` and the turn stops
until the user approves or declines every pending action of the turn; a new job then runs the
approved ones and continues. Limits per turn (model calls, tool calls, time) and the budgets
are checked before each model call.
"""

from __future__ import annotations

import copy
import logging
import random
import time
import traceback
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Any

from modora import _
from modora.addons.ai.tools import AiTool
from modora.addons.base.models.sys_audit import audit
from modora.ai import (
    Finished,
    Message,
    ProviderError,
    Request,
    TextDelta,
    ToolCall,
    ToolResult,
    Usage,
)
from modora.db.errors import is_retryable
from modora.exceptions import UserError
from modora.jobs import CONFLICT_RETRIES
from modora.orm import Environment
from modora.tools import json as fast_json

_logger = logging.getLogger(__name__)

#: Defaults of the ``sys.config`` parameters limiting one turn.
LIMITS = {"ai.max_steps": 20, "ai.max_tool_calls": 30, "ai.max_turn_seconds": 300}
#: Seconds between two pushes of streamed text.
PUSH_INTERVAL = 0.25
#: Longest tool result sent to the model (characters).
MAX_RESULT = 20_000
DECLINED = "The user declined this action; it was not run."
NOT_RUN = "Not run: the conversation moved on."


@dataclass
class _Turn:
    """What a turn needs from the database before the model is first asked."""

    chat_id: int
    client: Any
    model_id: str
    max_output: int
    system: str
    context: dict[str, Any]
    tools: list[AiTool]
    limits: dict[str, int]
    steps: int
    calls: int
    duration: float


class Agent:
    """Runs (or continues) the turn of run ``run_id`` as user ``uid``.

    ``cursor`` (tests): run every step on that cursor in a savepoint instead of committed
    transactions of their own.
    """

    def __init__(self, registry: Any, uid: int, context: dict[str, Any], run_id: int,
                 *, cursor: Any = None) -> None:  # fmt: skip
        self.registry = registry
        self.uid = uid
        self.context = context
        self.changed: set[str] = set()  # models changed by approved actions
        self.run_id = run_id
        self.cursor = cursor
        self.started = time.monotonic()

    # ------------------------------------------------------------ transactions
    def step[T](self, work: Callable[[Environment], T], su: bool = False) -> T:
        """Run ``work(env)`` in a short transaction as the user (``su``: as the superuser, for
        the run's own records), commit it and return its result.

        When it conflicts with another transaction (a lock, a concurrent update), it is rolled
        back and run again, up to :data:`~modora.jobs.CONFLICT_RETRIES` times with random
        backoff, like a request: ``work`` changes nothing but the database."""
        if self.cursor is not None:
            with self.cursor.savepoint():
                return work(Environment(self.cursor, self.uid, self.context, su=su))
        attempt = 0
        while True:
            cr = self.registry.cursor()
            try:
                result = work(Environment(cr, self.uid, self.context, su=su))
                cr.commit()
                return result
            except BaseException as exc:
                cr.rollback()
                if not is_retryable(exc) or attempt >= CONFLICT_RETRIES:
                    raise
                attempt += 1
                _logger.info("Ora: run %s: %s, retry %d", self.run_id, type(exc).__name__, attempt)
            finally:
                cr.close()
            time.sleep(random.uniform(0, min(0.05 * 2**attempt, 1.0)))

    def push(self, kind: str, payload: dict[str, Any]) -> None:
        """Send ``ai.chat/<kind>`` to the user's browser (its own short transaction)."""
        self.step(lambda env: env["sys.bus"]._send(
            f"user:{self.uid}", f"ai.chat/{kind}", {"run_id": self.run_id, **payload}), su=True)  # fmt: skip

    # ------------------------------------------------------------ the turn
    def run(self) -> str:
        """Run the turn until it ends or waits for the user; returns the run's outcome.
        Never raises: failures end the run with an error."""
        try:
            return self._run()
        except Exception as exc:  # recorded on the run, shown to the user
            _logger.exception("Ora: run %s failed", self.run_id)
            message = str(exc) if isinstance(exc, UserError | ProviderError) else (
                f"{type(exc).__name__}: {exc}")  # fmt: skip
            try:
                self.finish("error", error=message, trace=traceback.format_exc())
            except Exception:
                _logger.exception("Ora: could not record the failure of run %s", self.run_id)
            return "error"

    def _run(self) -> str:
        loaded = self.step(self._load, su=True)
        if isinstance(loaded, str):
            return loaded
        self.context = loaded.context
        client, tool_list, limits, chat_id = (
            loaded.client, loaded.tools, loaded.limits, loaded.chat_id)  # fmt: skip
        steps, calls = loaded.steps, loaded.calls
        tools = {tool.name: tool for tool in tool_list}
        # a turn continued after approvals: run what was approved, then go on
        if not self._resolve_actions(tools):
            return "waiting"
        while True:
            used = loaded.duration + time.monotonic() - self.started
            if steps >= limits["ai.max_steps"] or used >= limits["ai.max_turn_seconds"]:
                return self.finish("limit", answer="I stopped here: this turn reached its "
                                   "limit of steps or time. Ask me to continue if needed.")  # fmt: skip
            history = self.step(lambda env: self._prepare(env, chat_id))
            request = Request(loaded.model_id, history, system=loaded.system,
                              tools=[tool.spec() for tool in tool_list],
                              max_tokens=min(loaded.max_output or 8192, 16_384))  # fmt: skip
            response = self.ask(client, request)
            steps += 1
            message = response.message
            stored_id = self.store_answer(chat_id, response)
            self.push("message", {"chat_id": chat_id, "message_id": stored_id})
            if not message.tool_calls:
                outcome = "done" if response.stop_reason != "error" else "error"
                return self.finish(outcome)
            calls += len(message.tool_calls)
            if calls > limits["ai.max_tool_calls"]:
                self.store_results(chat_id, message.tool_calls, {})
                return self.finish("limit", answer="I stopped here: this turn reached its "
                                   "limit of tool calls. Ask me to continue if needed.")  # fmt: skip
            results, pending = self.call_tools(chat_id, message.tool_calls, tools)
            self.store_results(chat_id, message.tool_calls, results)
            if pending:
                self.wait_for(chat_id, pending)
                return "waiting"

    def _load(self, env: Environment) -> _Turn | str:
        """What the turn needs from the database, or the outcome of a run already over."""
        run = env["ai.run"].browse(self.run_id)
        if run.outcome not in ("running", "waiting"):
            return run.outcome
        chat = run.chat_id
        if not chat:
            raise UserError(_("The run has no chat."))
        llm = run.llm_id.with_env(env(su=False))
        llm._check_allowed()
        context = {**self.context, **chat._turn_context()}
        return _Turn(
            chat_id=chat.id,
            client=llm._provider()._client(),
            model_id=llm.sudo().model_id,
            max_output=llm.sudo().max_output,
            system=chat._system_prompt(),
            context=context,
            tools=chat._turn_tools(env(su=False, context=context)["ai.toolbox"]._tools()),
            limits={key: _int(env["sys.config"].get_param(key), default)
                    for key, default in LIMITS.items()},
            steps=run.steps,
            calls=len(run.tool_calls or []),
            duration=run.duration,
        )  # fmt: skip

    def _prepare(self, env: Environment, chat_id: int) -> list[Message]:
        """The conversation to send to the model, once the budgets allow another call."""
        env["ai.budget"]._check()
        chat = env["ai.chat"].browse(chat_id).sudo()
        history = chat._history()
        chat._tell_working()
        return history

    def store_answer(self, chat_id: int, response: Any) -> int:
        """Store the model's answer and what it used; returns the id of the message."""
        message = response.message

        def store(env: Environment) -> int:
            env["ai.run"].browse(self.run_id)._add_usage(response.usage, steps=1)
            return env["ai.chat.message"].create({
                "chat_id": chat_id, "role": "assistant", "content": message.text,
                "parts": message.to_json(), "run_id": self.run_id,
            }).id  # fmt: skip

        return self.step(store, su=True)

    def wait_for(self, chat_id: int, pending: list[int]) -> None:
        """Let the run wait until the user has decided about the ``pending`` actions."""

        def wait(env: Environment) -> None:
            env["ai.run"].browse(self.run_id).outcome = "waiting"
            env["mail.device"]._tell(env["ai.action"].browse(pending), [self.uid])
            chat = env["ai.chat"].browse(chat_id)
            if chat._answers_elsewhere():
                summaries = env["ai.action"].browse(pending).mapped("summary")
                chat._post_to_thread(
                    "I need your approval first:\n"
                    + "\n".join(summaries)
                    + f"\nApprove or decline it in {chat._ora_name()} (top bar)."
                )

        self.step(wait, su=True)
        self.push("action", {"chat_id": chat_id, "action_ids": pending})

    def ask(self, client: Any, request: Request) -> Any:
        """Call the model (no transaction open), pushing the text as it comes."""
        started = time.monotonic()
        buffer: list[str] = []
        last = time.monotonic()
        response = None
        events = client.stream(request)
        while True:
            with self.cursor.outside() if self.cursor is not None else nullcontext():
                event = next(events, None)
            if event is None:
                break
            if isinstance(event, TextDelta):
                buffer.append(event.text)
                if time.monotonic() - last >= PUSH_INTERVAL:
                    self.push("delta", {"text": "".join(buffer)})
                    buffer.clear()
                    last = time.monotonic()
            elif isinstance(event, Finished):
                response = event.response
        if buffer:
            self.push("delta", {"text": "".join(buffer)})
        if response is None:
            raise ProviderError("the model's answer ended early", retryable=True)
        duration = time.monotonic() - started
        self.step(lambda env: env["ai.run"].browse(self.run_id)._add_usage(Usage(), duration),
                  su=True)  # fmt: skip
        return response

    # ------------------------------------------------------------ tools
    def call_tools(self, chat_id: int, calls: list[ToolCall],
                   tools: dict[str, AiTool]) -> tuple[dict[str, ToolResult], list[int]]:  # fmt: skip
        """Run the tools that need no approval; returns their results and the ids of the
        actions created for the others."""
        results: dict[str, ToolResult] = {}
        pending: list[int] = []
        for call in calls:
            tool = tools.get(call.name)
            if tool is None:
                results[call.id] = ToolResult(call.id, call.name, f"Unknown tool {call.name!r}.",
                                              is_error=True)  # fmt: skip
                self.log(call, error="unknown tool")
            elif tool.confirm:
                action_id, error = self.propose(chat_id, call, tool)
                if error:
                    results[call.id] = ToolResult(call.id, call.name, error, is_error=True)
                    self.log(call, error=error)
                else:
                    pending.append(action_id)
                    self.log(call, action_id=action_id)
            else:
                results[call.id] = self.execute(call, tool)
        return results, pending

    def execute(self, call: ToolCall, tool: AiTool, action_id: int | None = None) -> ToolResult:
        """Run a tool as the user in a transaction of its own (rolled back if it fails)."""
        started = time.monotonic()

        def use(env: Environment) -> tuple[Any, str]:
            value = tool.run(env, copy.deepcopy(call.arguments))
            content = _as_text(value)
            if action_id is not None:
                action = env(su=True)["ai.action"].browse(action_id)
                action.write({"state": "done", "result": content[:2000]})
                audit(env, {"event": "ai", "model": call.arguments.get("model"),
                            "description": f"Ora: {action.summary or call.name}"[:500],
                            "values": {"via": "ai", "tool": call.name,
                                       "arguments": call.arguments}})  # fmt: skip
            return value, content

        try:
            value, content = self.step(use)
        except Exception as exc:  # the model is told, and may try otherwise
            error = str(exc) or type(exc).__name__
            if action_id is not None:
                self.step(lambda env: env["ai.action"].browse(action_id).write(
                    {"state": "failed", "result": error}), su=True)  # fmt: skip
            self.log(call, error=error, duration=time.monotonic() - started, action_id=action_id)
            return ToolResult(call.id, call.name, error, is_error=True)
        if action_id is not None:
            self.changed.add(str(call.arguments.get("model") or tool.model or ""))
        self.log(call, result=content, duration=time.monotonic() - started, action_id=action_id)
        if (
            call.name in ("open_record", "open_screen")
            and isinstance(value, dict)
            and value.get("open")
        ):
            self.push("open", {"url": value["open"]})  # the client opens it
        return ToolResult(call.id, call.name, content)

    def propose(self, chat_id: int, call: ToolCall, tool: AiTool) -> tuple[int, str | None]:
        """Create the pending action of a tool call that needs approval."""
        preview = tool.preview
        try:
            summary = (
                self.step(lambda env: preview(env, copy.deepcopy(call.arguments)))
                if preview
                else f"{call.name}: {fast_json.dumps(call.arguments).decode()}"
            )
        except Exception as exc:  # an impossible change is refused at once
            return 0, str(exc) or type(exc).__name__
        values = {"run_id": self.run_id, "chat_id": chat_id, "user_id": self.uid,
                  "tool": call.name, "call_id": call.id, "arguments": call.arguments,
                  "summary": summary}  # fmt: skip
        return self.step(lambda env: env["ai.action"].create(values).id, su=True), None

    def _resolve_actions(self, tools: dict[str, AiTool]) -> bool:
        """Run approved actions and answer declined ones; ``False`` while one waits."""

        def decided(env: Environment) -> tuple[int, list[Any]] | bool:
            actions = env["ai.action"].search(
                [("run_id", "=", self.run_id), ("state", "in", ["pending", "approved", "declined"])]
            )
            if not actions:
                return True
            if "pending" in actions.mapped("state"):
                return False
            env["ai.run"].browse(self.run_id).outcome = "running"
            return actions[0].chat_id.id, [
                (a.id, a.state, a.call_id, a.tool, dict(a.arguments or {})) for a in actions]  # fmt: skip

        found = self.step(decided, su=True)
        if isinstance(found, bool):
            return found
        chat_id, todo = found
        results: dict[str, ToolResult] = {}
        for action_id, state, call_id, name, arguments in todo:
            call = ToolCall(call_id, name, arguments)
            tool = tools.get(name)
            if state == "declined":
                results[call_id] = ToolResult(call_id, name, DECLINED, is_error=True)
                self.step(lambda env, id_=action_id: env["ai.action"].browse(id_).write(
                    {"result": DECLINED}), su=True)  # fmt: skip
                self.log(call, error="declined", action_id=action_id)
            elif tool is None:
                results[call_id] = ToolResult(call_id, name, f"Unknown tool {name!r}.", True)
            else:
                results[call_id] = self.execute(call, tool, action_id=action_id)
        self.step(lambda env: env["ai.chat"].browse(chat_id)._complete_tool_results(results),
                  su=True)  # fmt: skip
        return True

    def store_results(self, chat_id: int, calls: list[ToolCall],
                      results: dict[str, ToolResult]) -> None:  # fmt: skip
        """Store the results known so far (the others come once their actions are decided)."""
        parts = [results[call.id] for call in calls if call.id in results]
        values = {"chat_id": chat_id, "role": "tool", "run_id": self.run_id,
                  "content": "\n".join(f"{p.name}: {p.content[:200]}" for p in parts),
                  "parts": Message("user", list(parts)).to_json()}  # fmt: skip
        self.step(lambda env: env["ai.chat.message"].create(values), su=True)

    def log(self, call: ToolCall, **values: Any) -> None:
        entry = {"tool": call.name, "arguments": call.arguments,
                 **{k: (v[:2000] if isinstance(v, str) else v) for k, v in values.items()
                    if v is not None}}  # fmt: skip
        self.step(lambda env: env["ai.run"].browse(self.run_id)._log_tool_call(entry), su=True)

    # ------------------------------------------------------------ the end
    def finish(self, outcome: str, answer: str | None = None, error: str | None = None,
               trace: str | None = None) -> str:  # fmt: skip

        def end(env: Environment) -> int:
            run = env["ai.run"].browse(self.run_id)
            values: dict[str, Any] = {"outcome": outcome}
            if error:
                values["error"] = error if not trace else f"{error}\n\n{trace}"
            run.write(values)
            chat = run.chat_id
            if answer and chat:
                env["ai.chat.message"].create({"chat_id": chat.id, "role": "assistant",
                                               "content": answer, "run_id": run.id,
                                               "parts": Message.assistant(answer).to_json()})  # fmt: skip
            if chat:
                chat.last_date = run.write_date
                if chat._answers_elsewhere():  # asked with @Ora in a chatter: answer there too
                    said = answer or next((m.content for m in reversed(chat.message_ids)
                                           if m.role == "assistant" and m.content), None)  # fmt: skip
                    if outcome == "error":
                        said = f"I could not answer: {error}"
                    if said and outcome != "cancelled":
                        chat._post_to_thread(said)
            return chat.id

        chat_id = self.step(end, su=True)
        self.push("done", {"chat_id": chat_id, "outcome": outcome, "error": error,
                           "changed": sorted(m for m in self.changed if m)})  # fmt: skip
        return outcome


def _int(value: Any, default: int) -> int:
    try:
        return int(value) if value not in (None, False, "") else default
    except (TypeError, ValueError):
        return default


def _as_text(value: Any) -> str:
    text = value if isinstance(value, str) else fast_json.dumps(value, default=str).decode()
    if len(text) > MAX_RESULT:
        text = text[:MAX_RESULT] + f"… (cut: {len(text):,} characters in all)"
    return text
