# SPDX-License-Identifier: Apache-2.0
"""Normalised messages, tools, requests, responses and streaming events.

A conversation is a list of :class:`Message`; each holds parts: :class:`Text`,
:class:`Image`, :class:`Document`, :class:`ToolCall` (asked by the model),
:class:`ToolResult` (sent back) and :class:`Reasoning` (a provider's opaque reasoning block,
replayed unchanged to the same protocol and dropped for others). Every wire protocol
translates these to and from its own format, so the rest of Modora never sees one.
"""

from __future__ import annotations

import base64
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from modora.tools import json as fast_json

__all__ = [
    "Capabilities",
    "Document",
    "Event",
    "Finished",
    "Image",
    "Message",
    "ModelInfo",
    "Part",
    "ProviderError",
    "Reasoning",
    "Request",
    "Response",
    "Text",
    "TextDelta",
    "Tool",
    "ToolCall",
    "ToolCallEvent",
    "ToolResult",
    "Usage",
]


# ---------------------------------------------------------------- parts
@dataclass(slots=True)
class Text:
    text: str


@dataclass(slots=True)
class Image:
    """An image to show the model (PNG, JPEG, GIF or WebP bytes)."""

    data: bytes
    mimetype: str


@dataclass(slots=True)
class Document:
    """A document (a PDF, or any file with extracted ``text``). Models that read PDFs get
    the file; others get ``text`` (see :class:`Capabilities`)."""

    data: bytes
    mimetype: str
    name: str | None = None
    text: str | None = None


@dataclass(slots=True)
class ToolCall:
    """The model asks to run tool ``name`` with ``arguments``."""

    id: str
    name: str
    arguments: dict[str, Any]
    extra: dict[str, Any] = field(default_factory=dict)
    """What a protocol must replay with the call (keyed by protocol, e.g. Gemini's thought
    signature)."""


@dataclass(slots=True)
class ToolResult:
    """The result of a :class:`ToolCall`, as text (usually JSON)."""

    call_id: str
    name: str
    content: str
    is_error: bool = False


@dataclass(slots=True)
class Reasoning:
    """A provider's reasoning block, kept as it came (``protocol`` names who wrote it)."""

    protocol: str
    data: dict[str, Any]


Part = Text | Image | Document | ToolCall | ToolResult | Reasoning


@dataclass(slots=True)
class Message:
    role: Literal["user", "assistant"]
    parts: list[Part] = field(default_factory=list)

    @classmethod
    def user(cls, *parts: str | Part) -> Message:
        return cls("user", [Text(p) if isinstance(p, str) else p for p in parts])

    @classmethod
    def assistant(cls, *parts: str | Part) -> Message:
        return cls("assistant", [Text(p) if isinstance(p, str) else p for p in parts])

    @property
    def text(self) -> str:
        return "".join(p.text for p in self.parts if isinstance(p, Text))

    @property
    def tool_calls(self) -> list[ToolCall]:
        return [p for p in self.parts if isinstance(p, ToolCall)]

    @property
    def tool_results(self) -> list[ToolResult]:
        return [p for p in self.parts if isinstance(p, ToolResult)]

    def to_json(self) -> dict[str, Any]:
        """The message as JSON-friendly values (bytes in base64), for storage."""
        return {"role": self.role, "parts": [_part_to_json(p) for p in self.parts]}

    @classmethod
    def from_json(cls, value: Mapping[str, Any]) -> Message:
        """A message stored with :meth:`to_json`."""
        role = value.get("role")
        if role not in ("user", "assistant"):
            raise ValueError(f"unknown message role {role!r}")
        return cls(role, [_part_from_json(p) for p in value.get("parts") or []])


_PART_TYPES: dict[str, type] = {
    "text": Text, "image": Image, "document": Document, "tool_call": ToolCall,
    "tool_result": ToolResult, "reasoning": Reasoning,
}  # fmt: skip
_PART_NAMES = {cls: name for name, cls in _PART_TYPES.items()}


def _part_to_json(part: Part) -> dict[str, Any]:
    values: dict[str, Any] = {"type": _PART_NAMES[type(part)]}
    for name in part.__slots__:  # type: ignore[union-attr]
        value = getattr(part, name)
        values[name] = base64.b64encode(value).decode() if isinstance(value, bytes) else value
    return values


def _part_from_json(value: Mapping[str, Any]) -> Part:
    cls = _PART_TYPES.get(value.get("type", ""))
    if cls is None:
        raise ValueError(f"unknown message part {value.get('type')!r}")
    values = {name: value[name] for name in cls.__slots__ if name in value}  # type: ignore[attr-defined]
    if cls in (Image, Document) and isinstance(values.get("data"), str):
        values["data"] = base64.b64decode(values["data"])
    return cls(**values)


# ---------------------------------------------------------------- requests
@dataclass(frozen=True, slots=True)
class Tool:
    """A tool the model may call: ``parameters`` is a JSON Schema of an object."""

    name: str
    description: str
    parameters: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class Capabilities:
    """What a model accepts. The layer falls back when one is missing: images and PDFs are
    replaced by text, structured output is asked in the prompt and parsed from the answer,
    tools are described in the prompt and their calls parsed from JSON, and nothing is marked
    cacheable."""

    tools: bool = True
    images: bool = True
    pdf: bool = False
    structured_output: bool = False
    prompt_caching: bool = False

    @classmethod
    def from_mapping(cls, values: Mapping[str, Any] | None) -> Capabilities:
        known = {k: bool(v) for k, v in (values or {}).items() if k in cls.__slots__}
        return cls(**known)


@dataclass(frozen=True, slots=True)
class ModelInfo:
    """A model a provider offers, as its list of models describes it (what it leaves out is
    ``None``). ``chat`` is false for models that don't answer conversations (embeddings,
    images, speech, moderation)."""

    id: str
    name: str = ""
    context_window: int | None = None
    max_output: int | None = None
    chat: bool = True


@dataclass(frozen=True, slots=True)
class Request:
    """One call to a model.

    ``system`` and ``tools`` come first in every request and are marked cacheable where the
    provider supports it, so keep them stable between the calls of a conversation.
    ``output_schema`` asks for a JSON object matching the schema (read it from
    :attr:`Response.output`).
    """

    model: str
    messages: Sequence[Message]
    system: str | None = None
    tools: Sequence[Tool] = ()
    max_tokens: int = 8192
    temperature: float | None = None
    output_schema: Mapping[str, Any] | None = None
    cache: bool = True

    def with_(self, **changes: Any) -> Request:
        return replace(self, **changes)


# ---------------------------------------------------------------- responses
@dataclass(slots=True)
class Usage:
    """Tokens of one call: ``input_tokens`` excludes the cached ones."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
            self.cache_read_tokens + other.cache_read_tokens,
            self.cache_write_tokens + other.cache_write_tokens,
        )

    @property
    def total(self) -> int:
        return (self.input_tokens + self.output_tokens + self.cache_read_tokens
                + self.cache_write_tokens)  # fmt: skip


StopReason = Literal["end", "tool_calls", "max_tokens", "refusal", "error"]


@dataclass(slots=True)
class Response:
    message: Message
    stop_reason: StopReason
    usage: Usage
    model: str
    output: Any = None
    """With ``Request.output_schema``: the parsed JSON object of the answer."""

    @property
    def text(self) -> str:
        return self.message.text

    @property
    def tool_calls(self) -> list[ToolCall]:
        return self.message.tool_calls


# ---------------------------------------------------------------- streaming
@dataclass(slots=True)
class TextDelta:
    text: str


@dataclass(slots=True)
class ToolCallEvent:
    """A complete tool call (sent once its arguments are known)."""

    call: ToolCall


@dataclass(slots=True)
class Finished:
    response: Response


Event = TextDelta | ToolCallEvent | Finished


class ProviderError(Exception):
    """A provider refused or failed a call (after the retries)."""

    def __init__(self, message: str, status: int | None = None, retryable: bool = False) -> None:
        super().__init__(message)
        self.status = status
        self.retryable = retryable


# ---------------------------------------------------------------- helpers
def collect(events: Iterator[Event]) -> Response:
    """The :class:`Response` at the end of a stream."""
    for event in events:
        if isinstance(event, Finished):
            return event.response
    raise ProviderError("the stream ended without a response")


def parse_json_object(text: str) -> Any:
    """The JSON value of ``text``, or of its first ``{...}`` block (models without structured
    output wrap JSON in prose or code fences); ``None`` when there is none."""
    text = text.strip()
    for candidate in (text, _between(text, "{", "}"), _between(text, "[", "]")):
        if candidate:
            try:
                return fast_json.loads(candidate)
            except ValueError:
                continue
    return None


def _between(text: str, start: str, end: str) -> str | None:
    first, last = text.find(start), text.rfind(end)
    return text[first : last + 1] if 0 <= first < last else None
