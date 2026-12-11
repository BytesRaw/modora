# SPDX-License-Identifier: Apache-2.0
"""A small tool loop: call the model, run the tools it asks for, until it answers.

The ``ai`` addon's agent loop (approvals, transactions, budgets, streaming to the browser)
is built on the same steps; this helper serves code that needs a plain answer, such as
extraction and tests.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from modora.ai.base import Provider
from modora.ai.types import Message, Request, Response, ToolResult, Usage
from modora.tools import json as fast_json

__all__ = ["LoopResult", "run_tools"]


@dataclass
class LoopResult:
    response: Response
    messages: list[Message]
    usage: Usage = field(default_factory=Usage)
    steps: int = 0


def run_tools(
    provider: Provider,
    request: Request,
    handlers: Mapping[str, Callable[[dict[str, Any]], Any]],
    max_steps: int = 10,
) -> LoopResult:
    """Run ``request`` until the model stops calling tools (at most ``max_steps`` calls).

    ``handlers`` maps tool names to functions taking the arguments; their results are sent
    back as JSON, and an exception is sent back as an error result.
    """
    messages = list(request.messages)
    usage = Usage()
    for step in range(1, max_steps + 1):
        response = provider.complete(request.with_(messages=messages))
        usage = usage + response.usage
        messages.append(response.message)
        if not response.tool_calls:
            return LoopResult(response, messages, usage, step)
        results = []
        for call in response.tool_calls:
            handler = handlers.get(call.name)
            try:
                if handler is None:
                    raise LookupError(f"unknown tool {call.name!r}")
                value = handler(call.arguments)
                content, error = fast_json.dumps(value, default=str).decode(), False
            except Exception as exc:  # the model reads the error and may try again
                content, error = f"{type(exc).__name__}: {exc}", True
            results.append(ToolResult(call.id, call.name, content, error))
        messages.append(Message("user", list(results)))
    raise RuntimeError(f"the model was still calling tools after {max_steps} steps")
