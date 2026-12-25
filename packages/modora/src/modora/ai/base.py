# SPDX-License-Identifier: Apache-2.0
"""The provider base class: HTTP with retries, server-sent events, capability fallbacks.

A wire protocol subclasses :class:`Provider` and implements :meth:`Provider._events`: build
the payload of a :class:`~modora.ai.types.Request`, post it with :meth:`Provider._post` and
translate the stream into events. Everything a model lacks is handled here, before and after
the protocol runs (:func:`prepare`, :meth:`Provider.stream`).
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable, Iterator, Mapping
from email.utils import parsedate_to_datetime
from typing import Any, ClassVar

import httpx2 as httpx

from modora.ai.types import (
    Capabilities,
    Document,
    Event,
    Finished,
    Image,
    Message,
    ModelInfo,
    Part,
    ProviderError,
    Reasoning,
    Request,
    Response,
    Text,
    TextDelta,
    ToolCall,
    ToolCallEvent,
    ToolResult,
    collect,
    parse_json_object,
)
from modora.db import check_outside
from modora.tools import json as fast_json

__all__ = ["RETRY_STATUSES", "Provider", "count", "prepare", "server_sent_events"]

RETRY_STATUSES = frozenset({408, 409, 429, 500, 502, 503, 504, 529})
"""Statuses worth another try: timeouts, conflicts, rate limits, overload, server errors."""

MAX_DELAY = 60.0


class Provider:
    """A model provider speaking one wire protocol.

    ``capabilities`` gives the :class:`Capabilities` of models by id (``"*"``: any other
    model); without it every model gets the protocol's defaults. Calls that fail with a
    status of :data:`RETRY_STATUSES` or a network error are tried again up to
    ``max_retries`` times, waiting as the ``Retry-After`` header says or with exponential
    back-off (``backoff`` seconds, doubled each time, with jitter), at most a minute.
    """

    protocol: ClassVar[str] = ""
    default_base_url: ClassVar[str] = ""
    default_capabilities: ClassVar[Capabilities] = Capabilities()

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        *,
        capabilities: Mapping[str, Capabilities] | Capabilities | None = None,
        timeout: float = 300.0,
        max_retries: int = 4,
        backoff: float = 1.0,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.api_key = api_key
        self.base_url = (base_url or self.default_base_url).strip().rstrip("/")
        if isinstance(capabilities, Capabilities):
            capabilities = {"*": capabilities}
        self._capabilities = dict(capabilities or {})
        self.max_retries = max_retries
        self.backoff = backoff
        self._sleep = sleep
        self._client = client or httpx.Client(timeout=httpx.Timeout(timeout, connect=10.0))

    def close(self) -> None:
        self._client.close()

    def capabilities(self, model: str) -> Capabilities:
        found = self._capabilities.get(model) or self._capabilities.get("*")
        return found or self.default_capabilities

    # ------------------------------------------------------------ public API
    def stream(self, request: Request) -> Iterator[Event]:
        """Call the model and yield :class:`TextDelta` and :class:`ToolCallEvent` as they
        come, then :class:`Finished` with the whole response. Call it without holding a
        database connection (:meth:`modora.db.Cursor.outside`)."""
        caps = self.capabilities(request.model)
        prepared = prepare(request, caps, self.protocol)
        hold_text = bool(request.tools) and not caps.tools  # the text may be a tool call
        check_outside(f"the AI provider ({self.protocol})")
        try:
            for event in self._events(prepared, caps):
                if isinstance(event, Finished):
                    response = _finish(event.response, request, caps)
                    if hold_text and response.text:
                        yield TextDelta(response.text)
                    for call in response.tool_calls if hold_text else ():
                        yield ToolCallEvent(call)
                    yield Finished(response)
                    return
                if hold_text and isinstance(event, TextDelta):
                    continue
                yield event
        except ProviderError as error:
            if error.status != 404:
                raise
            raise ProviderError(  # a wrong address, or a model that is not served for chat
                f"{error} (no chat model {request.model!r} at {self.base_url}: check the base "
                "URL and the model id, and deactivate models that are not chat models)",
                404,
            ) from error
        raise ProviderError(f"{self.protocol}: the stream ended without a response")

    def complete(self, request: Request) -> Response:
        """Call the model and return the whole response."""
        return collect(self.stream(request))

    def models(self) -> list[ModelInfo]:
        """The models the provider offers, from its list of models (a request that costs no
        tokens; it also proves the key and the address). Raises :class:`ProviderError`."""
        raise ProviderError(f"{self.protocol}: the provider cannot list its models")

    # ------------------------------------------------------------ for protocols
    def _events(self, request: Request, caps: Capabilities) -> Iterator[Event]:
        raise NotImplementedError

    def _headers(self) -> dict[str, str]:
        return {}

    def _post(self, url: str, payload: Mapping[str, Any], stream: bool = True) -> httpx.Response:
        """POST ``payload`` as JSON and return the open response (raises
        :class:`ProviderError` on an error status, after the retries)."""
        body = fast_json.dumps(payload)
        headers = {"content-type": "application/json", **self._headers()}
        return self._send("POST", url, body, headers, stream)

    def _get(self, url: str, params: Mapping[str, Any] | None = None) -> Any:
        """GET ``url`` and return its JSON body (retried like :meth:`_post`)."""
        response = self._send("GET", url, None, self._headers(), False, params)
        try:
            return response.json()
        except ValueError as exc:
            raise ProviderError(f"{self.protocol}: {url} did not answer JSON") from exc

    def _send(
        self,
        method: str,
        url: str,
        body: bytes | None,
        headers: Mapping[str, str],
        stream: bool,
        params: Mapping[str, Any] | None = None,
    ) -> httpx.Response:
        check_outside(f"the AI provider ({self.protocol})")
        attempt = 0
        while True:
            try:
                built = self._client.build_request(method, url, content=body, headers=headers,
                                                   params=params)  # fmt: skip
                response = self._client.send(built, stream=stream)
            except httpx.TransportError as exc:
                if attempt >= self.max_retries:
                    raise ProviderError(f"{self.protocol}: {exc}", retryable=True) from exc
                self._sleep(self._delay(attempt, None))
                attempt += 1
                continue
            status = response.status_code
            if status < 400:
                return response
            retryable = status in RETRY_STATUSES
            if retryable and attempt < self.max_retries:
                delay = self._delay(attempt, response)
                response.close()
                self._sleep(delay)
                attempt += 1
                continue
            response.read()
            raise ProviderError(
                f"{self.protocol}: HTTP {status}: {_error_message(response)}", status, retryable
            )

    def _delay(self, attempt: int, response: httpx.Response | None) -> float:
        if response is not None:
            found = _retry_after(response.headers)
            if found is not None:
                return min(found, MAX_DELAY)
        return min(self.backoff * (2**attempt) * (0.75 + random.random() / 2), MAX_DELAY)


def count(value: Any) -> int | None:
    """``value`` when it is a positive integer (a token limit in a list of models), else
    ``None``."""
    return value if type(value) is int and value > 0 else None


def rows_of(body: Any, key: str, protocol: str) -> list[dict[str, Any]]:
    """The objects of list ``key`` in a JSON ``body`` (raises :class:`ProviderError`
    when there is no such list)."""
    rows = body.get(key) if isinstance(body, dict) else None
    if not isinstance(rows, list):
        raise ProviderError(f"{protocol}: the list of models has no {key!r}")
    return [row for row in rows if isinstance(row, dict)]


def server_sent_events(response: httpx.Response) -> Iterator[tuple[str, str]]:
    """``(event, data)`` of each server-sent event of a streamed response."""
    event, data = "", []
    try:
        for line in response.iter_lines():
            if not line:
                if data:
                    yield event or "message", "\n".join(data)
                event, data = "", []
                continue
            if line.startswith(":"):
                continue
            name, _, value = line.partition(":")
            value = value.removeprefix(" ")
            if name == "event":
                event = value
            elif name == "data":
                data.append(value)
        if data:
            yield event or "message", "\n".join(data)
    finally:
        response.close()


def _retry_after(headers: httpx.Headers) -> float | None:
    for name in ("retry-after-ms", "retry-after"):
        raw = headers.get(name)
        if not raw:
            continue
        try:
            value = float(raw)
            return value / 1000 if name == "retry-after-ms" else value
        except ValueError:
            try:
                return max(0.0, parsedate_to_datetime(raw).timestamp() - time.time())
            except (TypeError, ValueError):
                continue
    return None


def _error_message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text[:500]
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        return str(error.get("message") or error)
    if isinstance(body, list) and body and isinstance(body[0], dict):  # Gemini wraps errors
        return _error_message_of(body[0])
    return str(error or body)[:500]


def _error_message_of(body: Mapping[str, Any]) -> str:
    error = body.get("error")
    return str(error.get("message") if isinstance(error, dict) else body)[:500]


# ---------------------------------------------------------------- fallbacks
_TOOLS_PROMPT = """You can use tools. To use them, answer with only a JSON object, nothing else:
{"tool_calls": [{"name": "<tool name>", "arguments": {...}}]}
Results come back in the next message. When you need no tool, answer normally.
The tools:
"""
_SCHEMA_PROMPT = """Answer with only a JSON value matching this JSON Schema, without any other
text:
"""


def prepare(request: Request, caps: Capabilities, protocol: str) -> Request:
    """``request`` changed to what a model with ``caps`` accepts (see
    :class:`Capabilities`)."""
    system = request.system or ""
    if request.tools and not caps.tools:
        listing = "\n".join(
            f"- {tool.name}: {tool.description}\n  arguments: "
            f"{fast_json.dumps(tool.parameters).decode()}"
            for tool in request.tools
        )
        system = f"{system}\n\n{_TOOLS_PROMPT}{listing}".strip()
    if request.output_schema is not None and not caps.structured_output:
        schema = fast_json.dumps(request.output_schema).decode()
        system = f"{system}\n\n{_SCHEMA_PROMPT}{schema}".strip()
    messages = [_prepare_message(m, caps, protocol) for m in request.messages]
    return request.with_(
        system=system or None,
        messages=[m for m in messages if m.parts],
        tools=request.tools if caps.tools else (),
        output_schema=request.output_schema if caps.structured_output else None,
        cache=request.cache and caps.prompt_caching,
    )


def _prepare_message(message: Message, caps: Capabilities, protocol: str) -> Message:
    parts: list[Part] = []
    for part in message.parts:
        if isinstance(part, Reasoning):
            if part.protocol == protocol:
                parts.append(part)
        elif isinstance(part, Image) and not caps.images:
            parts.append(Text("[An image is attached here; this model cannot read images.]"))
        elif isinstance(part, Document):
            parts.append(_document(part, caps))
        elif isinstance(part, ToolCall) and not caps.tools:
            call = {"tool_calls": [{"name": part.name, "arguments": part.arguments}]}
            parts.append(Text(fast_json.dumps(call).decode()))
        elif isinstance(part, ToolResult) and not caps.tools:
            label = "error of" if part.is_error else "result of"
            parts.append(Text(f"Tool {label} {part.name}:\n{part.content}"))
        else:
            parts.append(part)
    return Message(message.role, parts)


def _document(part: Document, caps: Capabilities) -> Part:
    if part.mimetype == "application/pdf" and caps.pdf:
        return part
    if part.mimetype.startswith("image/") and caps.images:
        return Image(part.data, part.mimetype)
    title = f"Document {part.name}" if part.name else "Document"
    if part.text:
        return Text(f"{title} ({part.mimetype}):\n\n{part.text}")
    return Text(f"[{title} ({part.mimetype}) is attached; its text could not be extracted.]")


def _finish(response: Response, request: Request, caps: Capabilities) -> Response:
    """Parse what the fallbacks asked for in the text: tool calls, structured output."""
    if request.tools and not caps.tools:
        found = parse_json_object(response.text)
        calls = found.get("tool_calls") if isinstance(found, dict) else None
        if isinstance(calls, list) and calls:
            response.message = Message("assistant", [
                ToolCall(f"call_{index}", str(call.get("name")), dict(call.get("arguments") or {}))
                for index, call in enumerate(calls) if isinstance(call, dict)
            ])  # fmt: skip
            response.stop_reason = "tool_calls"
    if request.output_schema is not None and response.output is None and response.text:
        response.output = parse_json_object(response.text)
    return response
