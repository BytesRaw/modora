# SPDX-License-Identifier: Apache-2.0
"""A scripted provider for tests: answers come from a list, nothing goes over the network.

Each step of the script answers one call: a string (the text answer), a :class:`ToolCall`
or a list of them (the model calls tools), a :class:`Message`, a whole :class:`Response`,
or a callable taking the :class:`Request` and returning one of these. Every request is kept
in :attr:`FakeProvider.requests`, so tests can check what was sent.

A step can also be a plain mapping, for scripts kept as JSON (the ``ai`` addon's fake
provider): ``{"text": "..."}``, ``{"tool": "name", "arguments": {...}}`` or
``{"tools": [{"tool": ..., "arguments": ...}, ...]}``, optionally with ``"usage"``
(``{"input_tokens": .., "output_tokens": ..}``) and, in a ``"when"`` key, a text the last
user message must contain for the step to be used (steps without it are used in order).
"""

from __future__ import annotations

import itertools
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from typing import Any, ClassVar

from modora.ai.base import Provider
from modora.ai.types import (
    Capabilities,
    Event,
    Finished,
    Message,
    ModelInfo,
    ProviderError,
    Request,
    Response,
    Text,
    TextDelta,
    ToolCall,
    ToolCallEvent,
    Usage,
    parse_json_object,
)
from modora.db import check_outside

__all__ = ["FakeProvider"]

Step = (
    str
    | ToolCall
    | Sequence[ToolCall]
    | Message
    | Response
    | Mapping[str, Any]
    | Callable[[Request], Any]
)


class FakeProvider(Provider):
    protocol: ClassVar[str] = "fake"
    default_capabilities: ClassVar[Capabilities] = Capabilities(
        tools=True, images=True, pdf=True, structured_output=True, prompt_caching=True
    )

    def __init__(
        self,
        script: Sequence[Step] = (),
        *,
        capabilities: Mapping[str, Capabilities] | Capabilities | None = None,
        repeat_last: bool = False,
        **_options: Any,
    ) -> None:
        super().__init__(capabilities=capabilities, client=_NoClient())  # type: ignore[arg-type]
        self.script: list[Step] = list(script)
        self.repeat_last = repeat_last
        self.requests: list[Request] = []
        self._ids = itertools.count(1)
        self._lock = threading.Lock()

    def close(self) -> None:
        pass

    def models(self) -> list[ModelInfo]:
        """The models it was given capabilities for, else one ``scripted`` model."""
        check_outside("the AI provider (fake)")
        named = [model for model in self._capabilities if model != "*"]
        return [ModelInfo(model, model) for model in named or ["scripted"]]

    def _events(self, request: Request, caps: Capabilities) -> Iterator[Event]:
        with self._lock:
            self.requests.append(request)
            step = self._next_step(request)
        response = self._response(step, request)
        for part in response.message.parts:
            if isinstance(part, Text):
                for word in _chunks(part.text):
                    yield TextDelta(word)
            elif isinstance(part, ToolCall):
                yield ToolCallEvent(part)
        yield Finished(response)

    def _next_step(self, request: Request) -> Step:
        last = _last_user_text(request)
        for index, step in enumerate(self.script):
            when = step.get("when") if isinstance(step, Mapping) else None
            if when and str(when).lower() in last.lower():
                return self.script.pop(index)
        for index, step in enumerate(self.script):
            if not (isinstance(step, Mapping) and step.get("when")):
                if self.repeat_last and len(self.script) == 1:
                    return step
                return self.script.pop(index)
        raise ProviderError("fake: the script has no answer left", status=500)

    def _response(self, step: Step, request: Request) -> Response:
        if callable(step) and not isinstance(step, Mapping):
            step = step(request)
        usage = Usage(input_tokens=10 * len(request.messages), output_tokens=5)
        if isinstance(step, Response):
            return step
        if isinstance(step, Mapping):
            if step.get("usage"):
                usage = Usage(**{k: int(v) for k, v in step["usage"].items()})
            message = self._from_mapping(step)
        elif isinstance(step, Message):
            message = step
        elif isinstance(step, str):
            message = Message.assistant(step)
        elif isinstance(step, ToolCall):
            message = Message("assistant", [step])
        else:
            message = Message("assistant", list(step))  # type: ignore[arg-type]
        stop = "tool_calls" if message.tool_calls else "end"
        output = parse_json_object(message.text) if request.output_schema is not None else None
        return Response(message, stop, usage, request.model or "fake", output)

    def _from_mapping(self, step: Mapping[str, Any]) -> Message:
        parts: list[Any] = []
        if step.get("text"):
            parts.append(Text(str(step["text"])))
        calls = list(step.get("tools") or [])
        if step.get("tool"):
            calls.insert(0, {"tool": step["tool"], "arguments": step.get("arguments") or {}})
        parts.extend(
            ToolCall(
                f"fake_{next(self._ids)}", str(call["tool"]), dict(call.get("arguments") or {})
            )
            for call in calls
        )
        return Message("assistant", parts)


def _last_user_text(request: Request) -> str:
    for message in reversed(request.messages):
        if message.role == "user" and message.text:
            return message.text
    return ""


def _chunks(text: str) -> Iterator[str]:
    start = 0
    while start < len(text):
        end = text.find(" ", start + 1)
        end = len(text) if end < 0 else end
        yield text[start:end]
        start = end


class _NoClient:
    def close(self) -> None:
        pass
