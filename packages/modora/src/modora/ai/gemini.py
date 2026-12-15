# SPDX-License-Identifier: Apache-2.0
"""The Gemini ``generateContent`` protocol (``:streamGenerateContent?alt=sse``).

Tools and structured output are sent as JSON Schema (``parametersJsonSchema``,
``responseJsonSchema``); images and PDFs as inline data. Gemini caches repeated prompt
prefixes by itself; cached tokens are read from ``usageMetadata``. Thought signatures that
come with function calls are replayed with them.
"""

from __future__ import annotations

import base64
import re
from collections.abc import Iterator
from typing import Any, ClassVar
from urllib.parse import quote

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

__all__ = ["GeminiProvider"]

#: Model ids that the list marks for ``generateContent`` but that don't hold a conversation:
#: speech, images, music, transcription, and agents with tools of their own.
NOT_CHAT = re.compile(
    r"tts|image|nano-banana|lyria|imagen|veo|transcri|embed|audio|live|robotics|computer-use"
    r"|antigravity|deep-research|genie"
)

STOP_REASONS: dict[str, StopReason] = {
    "STOP": "end", "MAX_TOKENS": "max_tokens", "SAFETY": "refusal", "RECITATION": "refusal",
    "BLOCKLIST": "refusal", "PROHIBITED_CONTENT": "refusal", "SPII": "refusal",
}  # fmt: skip


class GeminiProvider(Provider):
    protocol: ClassVar[str] = "gemini"
    default_base_url: ClassVar[str] = "https://generativelanguage.googleapis.com/v1beta"
    default_capabilities: ClassVar[Capabilities] = Capabilities(
        tools=True, images=True, pdf=True, structured_output=True, prompt_caching=False
    )

    def _headers(self) -> dict[str, str]:
        return {"x-goog-api-key": self.api_key} if self.api_key else {}

    def models(self) -> list[ModelInfo]:
        found: list[ModelInfo] = []
        params: dict[str, Any] = {"pageSize": 1000}
        while True:  # in pages
            body = self._get(f"{self.base_url}/models", params)
            for row in rows_of(body, "models", self.protocol):
                model = str(row.get("name") or "").removeprefix("models/")
                if model:
                    methods = row.get("supportedGenerationMethods") or []
                    chat = "generateContent" in methods and not NOT_CHAT.search(model.lower())
                    found.append(ModelInfo(model, str(row.get("displayName") or model),
                                           context_window=count(row.get("inputTokenLimit")),
                                           max_output=count(row.get("outputTokenLimit")),
                                           chat=chat))  # fmt: skip
            if not body.get("nextPageToken"):
                return found
            params = {"pageSize": 1000, "pageToken": body["nextPageToken"]}

    def payload(self, request: Request) -> dict[str, Any]:
        """The JSON body of ``request`` (already prepared for the model's capabilities)."""
        payload: dict[str, Any] = {"contents": [_content(m) for m in request.messages]}
        if request.system:
            payload["systemInstruction"] = {"parts": [{"text": request.system}]}
        if request.tools:
            payload["tools"] = [{"functionDeclarations": [
                {"name": t.name, "description": t.description,
                 "parametersJsonSchema": dict(t.parameters)}
                for t in request.tools
            ]}]  # fmt: skip
        config: dict[str, Any] = {"maxOutputTokens": request.max_tokens}
        if request.temperature is not None:
            config["temperature"] = request.temperature
        if request.output_schema is not None:
            config["responseMimeType"] = "application/json"
            config["responseJsonSchema"] = dict(request.output_schema)
        payload["generationConfig"] = config
        return payload

    def _events(self, request: Request, caps: Capabilities) -> Iterator[Event]:
        model = request.model.removeprefix("models/")
        url = f"{self.base_url}/models/{quote(model, safe='-._')}:streamGenerateContent?alt=sse"
        response = self._post(url, self.payload(request))
        text: list[str] = []
        calls: list[ToolCall] = []
        usage = Usage()
        stop = "STOP"
        version = request.model
        for _event, data in server_sent_events(response):
            chunk = fast_json.loads(data)
            version = chunk.get("modelVersion") or version
            if chunk.get("usageMetadata"):
                usage = _usage(chunk["usageMetadata"])
            feedback = chunk.get("promptFeedback") or {}
            if feedback.get("blockReason") and not chunk.get("candidates"):
                stop = "SAFETY"
            for candidate in (chunk.get("candidates") or [])[:1]:
                for part in (candidate.get("content") or {}).get("parts") or []:
                    if part.get("thought"):
                        continue
                    if part.get("text"):
                        text.append(part["text"])
                        yield TextDelta(part["text"])
                    elif "functionCall" in part:
                        function = part["functionCall"]
                        extra = ({"gemini": {"thoughtSignature": part["thoughtSignature"]}}
                                 if part.get("thoughtSignature") else {})  # fmt: skip
                        call = ToolCall(function.get("id") or f"call_{len(calls)}",
                                        function.get("name", ""), dict(function.get("args") or {}),
                                        extra)  # fmt: skip
                        calls.append(call)
                        yield ToolCallEvent(call)
                if candidate.get("finishReason"):
                    stop = candidate["finishReason"]
        parts: list[Any] = [Text("".join(text))] if text else []
        parts.extend(calls)
        message = Message("assistant", parts)
        output = parse_json_object(message.text) if request.output_schema is not None else None
        reason = "tool_calls" if calls else STOP_REASONS.get(stop, "end")
        yield Finished(Response(message, reason, usage, version, output))


def _usage(raw: dict[str, Any]) -> Usage:
    cached = raw.get("cachedContentTokenCount") or 0
    return Usage(
        input_tokens=max((raw.get("promptTokenCount") or 0) - cached, 0),
        output_tokens=(raw.get("candidatesTokenCount") or 0) + (raw.get("thoughtsTokenCount") or 0),
        cache_read_tokens=cached,
    )


def _inline(mimetype: str, data: bytes) -> dict[str, Any]:
    return {"inlineData": {"mimeType": mimetype, "data": base64.b64encode(data).decode("ascii")}}


def _content(message: Message) -> dict[str, Any]:
    parts: list[dict[str, Any]] = []
    for part in message.parts:
        if isinstance(part, Text):
            parts.append({"text": part.text})
        elif isinstance(part, Image | Document):
            parts.append(_inline(part.mimetype, part.data))
        elif isinstance(part, ToolCall):
            item: dict[str, Any] = {"functionCall": {"name": part.name, "args": part.arguments}}
            if not part.id.startswith("call_"):
                item["functionCall"]["id"] = part.id
            signature = (part.extra.get("gemini") or {}).get("thoughtSignature")
            if signature:
                item["thoughtSignature"] = signature
            parts.append(item)
        elif isinstance(part, ToolResult):
            try:
                value = fast_json.loads(part.content)
            except ValueError:
                value = part.content
            answer = {"error": value} if part.is_error else (
                value if isinstance(value, dict) else {"result": value})  # fmt: skip
            response: dict[str, Any] = {"name": part.name, "response": answer}
            if not part.call_id.startswith("call_"):
                response["id"] = part.call_id
            parts.append({"functionResponse": response})
    return {"role": "model" if message.role == "assistant" else "user", "parts": parts}
