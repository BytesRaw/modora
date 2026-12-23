# SPDX-License-Identifier: Apache-2.0
"""The agent loop: one turn of a chat with Ora (ARCHITECTURE §9.8).

A turn runs as a job (``ai.run._job_turn``). It never holds a database transaction while the
model works: each step (load the conversation, run a tool, store an answer, push streamed
text over the bus) opens a cursor, commits and closes it, and the model is called between
steps. Tools run as the user, through the same entry point as RPC (:mod:`modora.addons.ai.tools`).
A tool marked ``confirm`` is not run: it becomes a pending ``ai.action`` and the turn stops
until the user approves or declines every pending action of the turn; a new job then runs the
approved ones and continues. Limits per turn (model calls, tool calls, time) and the budgets
are checked before each model call.
"""

from __future__ import annotations

import logging
import time
import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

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
from modora.exceptions import UserError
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
    @contextmanager
    def step(self, su: bool = False) -> Iterator[Environment]:
        """A short transaction as the user (``su``: as the superuser, for the run's own
        records), committed when the block ends."""
        if self.cursor is not None:
            with self.cursor.savepoint():
                yield Environment(self.cursor, self.uid, self.context, su=su)
            return
        cr = self.registry.cursor()
        try:
            yield Environment(cr, self.uid, self.context, su=su)
            cr.commit()
        except BaseException:
            cr.rollback()
            raise
        finally:
            cr.close()

    def push(self, kind: str, payload: dict[str, Any]) -> None:
        """Send ``ai.chat/<kind>`` to the user's browser (its own short transaction)."""
        with self.step(su=True) as env:
            env["sys.bus"]._send(f"user:{self.uid}", f"ai.chat/{kind}",
                                 {"run_id": self.run_id, **payload})  # fmt: skip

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
        with self.step(su=True) as env:
            run = env["ai.run"].browse(self.run_id)
            if run.outcome not in ("running", "waiting"):
                return run.outcome
            chat = run.chat_id
            if not chat:
                raise UserError("The run has no chat.")
            llm = run.llm_id.with_env(env(su=False))
            llm._check_allowed()
            client = llm._provider()._client()
            model_id, max_output = llm.sudo().model_id, llm.sudo().max_output
            system = chat._system_prompt()
            self.context = {**self.context, **chat._turn_context()}
            tool_list = chat._turn_tools(env(su=False, context=self.context)["ai.toolbox"]._tools())
            limits = {key: _int(env["sys.config"].get_param(key), default)
                      for key, default in LIMITS.items()}  # fmt: skip
            steps, calls = run.steps, len(run.tool_calls or [])
            elapsed = run.duration
            chat_id = chat.id
        tools = {tool.name: tool for tool in tool_list}
        # a turn continued after approvals: run what was approved, then go on
        if not self._resolve_actions(tools):
            return "waiting"
        while True:
            used = elapsed + time.monotonic() - self.started
            if steps >= limits["ai.max_steps"] or used >= limits["ai.max_turn_seconds"]:
                return self.finish("limit", answer="I stopped here: this turn reached its "
                                   "limit of steps or time. Ask me to continue if needed.")  # fmt: skip
            with self.step() as env:
                env["ai.budget"]._check()
                chat = env["ai.chat"].browse(chat_id).sudo()
                history = chat._history()
                chat._tell_working()
            request = Request(model_id, history, system=system,
                              tools=[tool.spec() for tool in tool_list],
                              max_tokens=min(max_output or 8192, 16_384))  # fmt: skip
            response = self.ask(client, request)
            steps += 1
            message = response.message
            with self.step(su=True) as env:
                run = env["ai.run"].browse(self.run_id)
                run._add_usage(response.usage, steps=1)
                stored = env["ai.chat.message"].create({
                    "chat_id": chat_id, "role": "assistant", "content": message.text,
                    "parts": message.to_json(), "run_id": self.run_id,
                })  # fmt: skip
                stored_id = stored.id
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
                with self.step(su=True) as env:
                    env["ai.run"].browse(self.run_id).outcome = "waiting"
                    chat = env["ai.chat"].browse(chat_id)
                    if chat._answers_elsewhere():
                        summaries = env["ai.action"].browse(pending).mapped("summary")
                        chat._post_to_thread(
                            "I need your approval first:\n"
                            + "\n".join(summaries)
                            + f"\nApprove or decline it in {chat._ora_name()} (top bar)."
                        )
                self.push("action", {"chat_id": chat_id, "action_ids": pending})
                return "waiting"

    def ask(self, client: Any, request: Request) -> Any:
        """Call the model (no transaction open), pushing the text as it comes."""
        started = time.monotonic()
        buffer: list[str] = []
        last = time.monotonic()
        response = None
        for event in client.stream(request):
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
        with self.step(su=True) as env:
            env["ai.run"].browse(self.run_id)._add_usage(Usage(), time.monotonic() - started)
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
        try:
            with self.step() as env:
                value = tool.run(env, dict(call.arguments))
                content = _as_text(value)
                if action_id is not None:
                    env(su=True)["ai.action"].browse(action_id).write(
                        {"state": "done", "result": content[:2000]})  # fmt: skip
                    action = env(su=True)["ai.action"].browse(action_id)
                    self.changed.add(str(call.arguments.get("model") or tool.model or ""))
                    audit(env, {"event": "ai", "model": call.arguments.get("model"),
                                "description": f"Ora: {action.summary or call.name}"[:500],
                                "values": {"via": "ai", "tool": call.name,
                                           "arguments": call.arguments}})  # fmt: skip
        except Exception as exc:  # the model is told, and may try otherwise
            error = str(exc) or type(exc).__name__
            if action_id is not None:
                with self.step(su=True) as env:
                    env["ai.action"].browse(action_id).write({"state": "failed", "result": error})
            self.log(call, error=error, duration=time.monotonic() - started, action_id=action_id)
            return ToolResult(call.id, call.name, error, is_error=True)
        self.log(call, result=content, duration=time.monotonic() - started, action_id=action_id)
        if call.name == "open_record" and isinstance(value, dict) and value.get("open"):
            self.push("open", {"url": value["open"]})  # the client opens it
        return ToolResult(call.id, call.name, content)

    def propose(self, chat_id: int, call: ToolCall, tool: AiTool) -> tuple[int, str | None]:
        """Create the pending action of a tool call that needs approval."""
        try:
            with self.step() as env:
                summary = tool.preview(env, dict(call.arguments)) if tool.preview else (
                    f"{call.name}: {fast_json.dumps(call.arguments).decode()}")  # fmt: skip
        except Exception as exc:  # an impossible change is refused at once
            return 0, str(exc) or type(exc).__name__
        with self.step(su=True) as env:
            action = env["ai.action"].create({
                "run_id": self.run_id, "chat_id": chat_id, "user_id": self.uid,
                "tool": call.name, "call_id": call.id, "arguments": call.arguments,
                "summary": summary,
            })  # fmt: skip
            return action.id, None

    def _resolve_actions(self, tools: dict[str, AiTool]) -> bool:
        """Run approved actions and answer declined ones; ``False`` while one waits."""
        with self.step(su=True) as env:
            actions = env["ai.action"].search(
                [("run_id", "=", self.run_id), ("state", "in", ["pending", "approved", "declined"])]
            )
            if not actions:
                return True
            if "pending" in actions.mapped("state"):
                return False
            todo = [(a.id, a.state, a.call_id, a.tool, dict(a.arguments or {})) for a in actions]
            chat_id = actions[0].chat_id.id
            env["ai.run"].browse(self.run_id).outcome = "running"
        results: dict[str, ToolResult] = {}
        for action_id, state, call_id, name, arguments in todo:
            call = ToolCall(call_id, name, arguments)
            tool = tools.get(name)
            if state == "declined":
                results[call_id] = ToolResult(call_id, name, DECLINED, is_error=True)
                with self.step(su=True) as env:
                    env["ai.action"].browse(action_id).result = DECLINED
                self.log(call, error="declined", action_id=action_id)
            elif tool is None:
                results[call_id] = ToolResult(call_id, name, f"Unknown tool {name!r}.", True)
            else:
                results[call_id] = self.execute(call, tool, action_id=action_id)
        with self.step(su=True) as env:
            env["ai.chat"].browse(chat_id)._complete_tool_results(results)
        return True

    def store_results(self, chat_id: int, calls: list[ToolCall],
                      results: dict[str, ToolResult]) -> None:  # fmt: skip
        """Store the results known so far (the others come once their actions are decided)."""
        parts = [results[call.id] for call in calls if call.id in results]
        with self.step(su=True) as env:
            env["ai.chat.message"].create({
                "chat_id": chat_id, "role": "tool", "run_id": self.run_id,
                "content": "\n".join(f"{p.name}: {p.content[:200]}" for p in parts),
                "parts": Message("user", list(parts)).to_json(),
            })  # fmt: skip

    def log(self, call: ToolCall, **values: Any) -> None:
        entry = {"tool": call.name, "arguments": call.arguments,
                 **{k: (v[:2000] if isinstance(v, str) else v) for k, v in values.items()
                    if v is not None}}  # fmt: skip
        with self.step(su=True) as env:
            env["ai.run"].browse(self.run_id)._log_tool_call(entry)

    # ------------------------------------------------------------ the end
    def finish(self, outcome: str, answer: str | None = None, error: str | None = None,
               trace: str | None = None) -> str:  # fmt: skip
        with self.step(su=True) as env:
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
            chat_id = chat.id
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
