# SPDX-License-Identifier: Apache-2.0
"""The OpenAI Chat Completions protocol (``POST <base>/chat/completions``, streamed).

With a ``base_url`` it speaks to every OpenAI-compatible server, local ones included (their
models usually lack PDF input and structured output: say so in the capabilities). OpenAI
caches long prompt prefixes by itself, so nothing is marked; cached tokens are read from
``usage.prompt_tokens_details``.
"""

from __future__ import annotations

import base64
import re
from collections.abc import Iterator
from typing import Any, ClassVar

from modora.ai.base import Provider, count, rows_of, server_sent_events
from modora.ai.types import (
    Capabilities,
    Document,
    Event,
    Finished,
    Image,
    Message,
    ModelInfo,
    Request,
    Response,
    StopReason,
    Text,
    TextDelta,
    ToolCall,
    ToolCallEvent,
    ToolResult,
    Usage,
    parse_json_object,
)
from modora.tools import json as fast_json

__all__ = ["OpenAIProvider"]

OPENAI_URL = "https://api.openai.com/v1"
#: Model ids of OpenAI-compatible lists that are not chat models (the lists don't say).
NOT_CHAT = re.compile(
    r"embed|rerank|moderation|whisper|tts|transcri|speech|audio|dall-e|image|video|clip"
    r"|guard|safety|detect|starcoder|gliner"
)
STOP_REASONS: dict[str, StopReason] = {
    "stop": "end", "tool_calls": "tool_calls", "function_call": "tool_calls",
    "length": "max_tokens", "content_filter": "refusal",
}  # fmt: skip


class OpenAIProvider(Provider):
    protocol: ClassVar[str] = "openai"
    default_base_url: ClassVar[str] = OPENAI_URL
    default_capabilities: ClassVar[Capabilities] = Capabilities(
        tools=True, images=True, pdf=True, structured_output=True, prompt_caching=False
    )

    def _headers(self) -> dict[str, str]:
        return {"authorization": f"Bearer {self.api_key}"} if self.api_key else {}

    def models(self) -> list[ModelInfo]:
        body = self._get(f"{self.base_url}/models")
        found = []
        for row in rows_of(body, "data", self.protocol):
            model = row.get("id")
            if isinstance(model, str) and model:
                window = count(row.get("context_window")) or count(row.get("context_length"))
                found.append(ModelInfo(model, model, context_window=window,
                                       chat=_is_chat(model, row)))  # fmt: skip
        return found

    def payload(self, request: Request) -> dict[str, Any]:
        """The JSON body of ``request`` (already prepared for the model's capabilities)."""
        messages: list[dict[str, Any]] = []
        if request.system:
            messages.append({"role": "system", "content": request.system})
        for message in request.messages:
            messages.extend(_messages(message))
        payload: dict[str, Any] = {
            "model": request.model,
            "messages": messages,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        # OpenAI's own API names the limit max_completion_tokens; compatible servers know
        # the older max_tokens
        limit = "max_completion_tokens" if self.base_url == OPENAI_URL else "max_tokens"
        payload[limit] = request.max_tokens
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        if request.tools:
            payload["tools"] = [
                {"type": "function", "function": {
                    "name": t.name, "description": t.description, "parameters": dict(t.parameters)}}
                for t in request.tools
            ]  # fmt: skip
        if request.output_schema is not None:
            payload["response_format"] = {"type": "json_schema", "json_schema": {
                "name": "output", "schema": dict(request.output_schema)}}  # fmt: skip
        return payload

    def _events(self, request: Request, caps: Capabilities) -> Iterator[Event]:
        response = self._post(f"{self.base_url}/chat/completions", self.payload(request))
        text: list[str] = []
        calls: dict[int, dict[str, Any]] = {}
        usage = Usage()
        model, stop = request.model, "stop"
        for _event, data in server_sent_events(response):
            if data.strip() == "[DONE]":
                break
            chunk = fast_json.loads(data)
            model = chunk.get("model") or model
            if chunk.get("usage"):
                usage = _usage(chunk["usage"])
            for choice in chunk.get("choices") or []:
                delta = choice.get("delta") or {}
                if delta.get("content"):
                    text.append(delta["content"])
                    yield TextDelta(delta["content"])
                for call in delta.get("tool_calls") or []:
                    found = calls.setdefault(call.get("index", len(calls)),
                                             {"id": "", "name": "", "arguments": ""})  # fmt: skip
                    found["id"] = call.get("id") or found["id"]
                    function = call.get("function") or {}
                    found["name"] += function.get("name") or ""
                    found["arguments"] += function.get("arguments") or ""
                if choice.get("finish_reason"):
                    stop = choice["finish_reason"]
        parts: list[Any] = [Text("".join(text))] if text else []
        for index in sorted(calls):
            found = calls[index]
            call = ToolCall(found["id"] or f"call_{index}", found["name"],
                            _arguments(found["arguments"]))  # fmt: skip
            parts.append(call)
            yield ToolCallEvent(call)
        message = Message("assistant", parts)
        output = parse_json_object(message.text) if request.output_schema is not None else None
        reason = "tool_calls" if calls else STOP_REASONS.get(stop, "end")
        yield Finished(Response(message, reason, usage, model, output))


def _is_chat(model: str, row: dict[str, Any]) -> bool:
    """Whether a listed model answers chat completions: by the endpoints or type the list
    gives (some compatible servers do), else by its id."""
    endpoints = row.get("supported_endpoints")
    if isinstance(endpoints, list) and endpoints:
        return any(isinstance(e, str) and e.endswith("chat/completions") for e in endpoints)
    kind = row.get("model_type")
    if isinstance(kind, str) and NOT_CHAT.search(kind.lower()):
        return False
    return not NOT_CHAT.search(model.lower())


def _arguments(text: str) -> dict[str, Any]:
    if not text.strip():
        return {}
    try:
        value = fast_json.loads(text)
    except ValueError:
        return {"__invalid_json__": text}
    return value if isinstance(value, dict) else {"value": value}


def _usage(raw: dict[str, Any]) -> Usage:
    cached = (raw.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
    return Usage(
        input_tokens=max((raw.get("prompt_tokens") or 0) - cached, 0),
        output_tokens=raw.get("completion_tokens") or 0,
        cache_read_tokens=cached,
    )


def _data_url(mimetype: str, data: bytes) -> str:
    return f"data:{mimetype};base64,{base64.b64encode(data).decode('ascii')}"


def _messages(message: Message) -> list[dict[str, Any]]:
    """One message, or several: tool results are messages of their own."""
    if message.role == "assistant":
        text = "".join(p.text for p in message.parts if isinstance(p, Text))
        calls = [
            {"id": p.id, "type": "function",
             "function": {"name": p.name, "arguments": fast_json.dumps(p.arguments).decode()}}
            for p in message.parts if isinstance(p, ToolCall)
        ]  # fmt: skip
        result: dict[str, Any] = {"role": "assistant", "content": text or None}
        if calls:
            result["tool_calls"] = calls
        return [result]
    results = [
        {"role": "tool", "tool_call_id": p.call_id, "content": p.content}
        for p in message.parts if isinstance(p, ToolResult)
    ]  # fmt: skip
    content: list[dict[str, Any]] = []
    for part in message.parts:
        if isinstance(part, Text):
            content.append({"type": "text", "text": part.text})
        elif isinstance(part, Image):
            content.append({"type": "image_url",
                            "image_url": {"url": _data_url(part.mimetype, part.data)}})  # fmt: skip
        elif isinstance(part, Document):
            content.append({"type": "file", "file": {
                "filename": part.name or "document.pdf",
                "file_data": _data_url(part.mimetype, part.data)}})  # fmt: skip
    if content:
        only_text = all(c["type"] == "text" for c in content)
        value: Any = "\n\n".join(c["text"] for c in content) if only_text else content
        results.append({"role": "user", "content": value})
    return results
