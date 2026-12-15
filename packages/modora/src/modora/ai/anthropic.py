# SPDX-License-Identifier: Apache-2.0
"""The Anthropic Messages protocol (``POST /v1/messages``, streamed).

The system prompt and the tools are marked cacheable (``cache_control``) when the request
allows caching; structured output uses ``output_config.format``; PDFs and images go as
``document`` and ``image`` blocks; reasoning (``thinking``) blocks are replayed unchanged.
"""

from __future__ import annotations

import base64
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
    ProviderError,
    Reasoning,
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

__all__ = ["AnthropicProvider"]

API_VERSION = "2026-10-21"
CACHE = {"type": "ephemeral"}
STOP_REASONS: dict[str, StopReason] = {
    "end_turn": "end", "stop_sequence": "end", "pause_turn": "end",
    "tool_use": "tool_calls", "max_tokens": "max_tokens", "refusal": "refusal",
}  # fmt: skip


class AnthropicProvider(Provider):
    protocol: ClassVar[str] = "anthropic"
    default_base_url: ClassVar[str] = "https://api.anthropic.com"
    default_capabilities: ClassVar[Capabilities] = Capabilities(
        tools=True, images=True, pdf=True, structured_output=True, prompt_caching=True
    )

    def _headers(self) -> dict[str, str]:
        headers = {"anthropic-version": API_VERSION}
        if self.api_key:
            headers["x-api-key"] = self.api_key
        return headers

    def models(self) -> list[ModelInfo]:
        found: list[ModelInfo] = []
        params: dict[str, Any] = {"limit": 1000}
        while True:  # in pages
            body = self._get(f"{self.base_url}/v1/models", params)
            for row in rows_of(body, "data", self.protocol):
                model = row.get("id")
                if isinstance(model, str) and model:
                    found.append(ModelInfo(model, str(row.get("display_name") or model),
                                           context_window=count(row.get("max_input_tokens")),
                                           max_output=count(row.get("max_tokens"))))  # fmt: skip
            if not body.get("has_more") or not body.get("last_id"):
                return found
            params = {"limit": 1000, "after_id": body["last_id"]}

    def payload(self, request: Request) -> dict[str, Any]:
        """The JSON body of ``request`` (already prepared for the model's capabilities)."""
        payload: dict[str, Any] = {
            "model": request.model,
            "max_tokens": request.max_tokens,
            "messages": [_message(m) for m in request.messages],
            "stream": True,
        }
        if request.system:
            block: dict[str, Any] = {"type": "text", "text": request.system}
            if request.cache:
                block["cache_control"] = CACHE
            payload["system"] = [block]
        if request.tools:
            tools = [{"name": t.name, "description": t.description,
                      "input_schema": dict(t.parameters)} for t in request.tools]  # fmt: skip
            if request.cache:
                tools[-1]["cache_control"] = CACHE
            payload["tools"] = tools
        if request.output_schema is not None:
            schema = {"type": "json_schema", "schema": dict(request.output_schema)}
            payload["output_config"] = {"format": schema}
        return payload

    def _events(self, request: Request, caps: Capabilities) -> Iterator[Event]:
        response = self._post(f"{self.base_url}/v1/messages", self.payload(request))
        blocks: dict[int, dict[str, Any]] = {}
        usage = Usage()
        model, stop = request.model, "end"
        for event, data in server_sent_events(response):
            if event == "ping":
                continue
            item = fast_json.loads(data)
            kind = item.get("type")
            if kind == "error":
                error = item.get("error") or {}
                retryable = error.get("type") in ("overloaded_error", "api_error")
                raise ProviderError(f"anthropic: {error.get('message') or error}",
                                    retryable=retryable)  # fmt: skip
            if kind == "message_start":
                message = item.get("message") or {}
                model = message.get("model") or model
                usage = _usage(message.get("usage") or {})
            elif kind == "content_block_start":
                blocks[item["index"]] = dict(item.get("content_block") or {})
            elif kind == "content_block_delta":
                block, delta = blocks[item["index"]], item.get("delta") or {}
                dtype = delta.get("type")
                if dtype == "text_delta":
                    block["text"] = block.get("text", "") + delta["text"]
                    yield TextDelta(delta["text"])
                elif dtype == "input_json_delta":
                    block["partial"] = block.get("partial", "") + delta.get("partial_json", "")
                elif dtype == "thinking_delta":
                    block["thinking"] = block.get("thinking", "") + delta.get("thinking", "")
                elif dtype == "signature_delta":
                    block["signature"] = block.get("signature", "") + delta.get("signature", "")
            elif kind == "content_block_stop":
                block = blocks[item["index"]]
                if block.get("type") == "tool_use":
                    block["input"] = _arguments(block.pop("partial", ""))
                    yield ToolCallEvent(ToolCall(block["id"], block["name"], block["input"]))
            elif kind == "message_delta":
                stop = (item.get("delta") or {}).get("stop_reason") or stop
                late = item.get("usage") or {}
                usage.output_tokens = late.get("output_tokens", usage.output_tokens)
                for key, attr in (("input_tokens", "input_tokens"),
                                  ("cache_read_input_tokens", "cache_read_tokens"),
                                  ("cache_creation_input_tokens", "cache_write_tokens")):  # fmt: skip
                    if late.get(key) is not None:
                        setattr(usage, attr, late[key])
            elif kind == "message_stop":
                break
        parts = [p for p in (_part(blocks[i]) for i in sorted(blocks)) if p is not None]
        message = Message("assistant", parts)
        output = parse_json_object(message.text) if request.output_schema is not None else None
        yield Finished(Response(message, STOP_REASONS.get(stop, "end"), usage, model, output))


def _arguments(text: str) -> dict[str, Any]:
    if not text:
        return {}
    try:
        value = fast_json.loads(text)
    except ValueError:
        return {"__invalid_json__": text}
    return value if isinstance(value, dict) else {"value": value}


def _usage(raw: dict[str, Any]) -> Usage:
    return Usage(
        input_tokens=raw.get("input_tokens") or 0,
        output_tokens=raw.get("output_tokens") or 0,
        cache_read_tokens=raw.get("cache_read_input_tokens") or 0,
        cache_write_tokens=raw.get("cache_creation_input_tokens") or 0,
    )


def _part(block: dict[str, Any]) -> Any:
    kind = block.get("type")
    if kind == "text":
        return Text(block.get("text", "")) if block.get("text") else None
    if kind == "tool_use":
        return ToolCall(block["id"], block["name"], block.get("input") or {})
    if kind in ("thinking", "redacted_thinking"):
        return Reasoning("anthropic", {k: v for k, v in block.items() if k != "partial"})
    return None


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _message(message: Message) -> dict[str, Any]:
    content: list[dict[str, Any]] = []
    for part in message.parts:
        if isinstance(part, Text):
            content.append({"type": "text", "text": part.text})
        elif isinstance(part, Image):
            content.append({"type": "image", "source": {
                "type": "base64", "media_type": part.mimetype, "data": _b64(part.data)}})  # fmt: skip
        elif isinstance(part, Document):
            block: dict[str, Any] = {"type": "document", "source": {
                "type": "base64", "media_type": part.mimetype, "data": _b64(part.data)}}  # fmt: skip
            if part.name:
                block["title"] = part.name
            content.append(block)
        elif isinstance(part, ToolCall):
            content.append({"type": "tool_use", "id": part.id, "name": part.name,
                            "input": part.arguments})  # fmt: skip
        elif isinstance(part, ToolResult):
            content.append({"type": "tool_result", "tool_use_id": part.call_id,
                            "content": part.content, "is_error": part.is_error})  # fmt: skip
        elif isinstance(part, Reasoning):
            content.append(dict(part.data))
    return {"role": message.role, "content": content}
