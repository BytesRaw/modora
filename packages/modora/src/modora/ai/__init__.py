# SPDX-License-Identifier: Apache-2.0
"""Model providers for the assistant Ora (ARCHITECTURE §9.8): normalised messages, tools as
JSON Schema, streaming events, structured output and usage, over three wire protocols written
on ``httpx2`` (no vendor SDKs) and a scripted fake for tests.

>>> provider = make_provider("anthropic", api_key="…")
>>> response = provider.complete(Request("claude-opus-5-5", [Message.user("Hello")]))
"""

from __future__ import annotations

from typing import Any

from modora.ai.anthropic import AnthropicProvider
from modora.ai.base import Provider
from modora.ai.fake import FakeProvider
from modora.ai.gemini import GeminiProvider
from modora.ai.loop import LoopResult, run_tools
from modora.ai.openai import OpenAIProvider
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
    Tool,
    ToolCall,
    ToolCallEvent,
    ToolResult,
    Usage,
)

__all__ = [
    "PROTOCOLS",
    "AnthropicProvider",
    "Capabilities",
    "Document",
    "Event",
    "FakeProvider",
    "Finished",
    "GeminiProvider",
    "Image",
    "LoopResult",
    "Message",
    "ModelInfo",
    "OpenAIProvider",
    "Part",
    "Provider",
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
    "make_provider",
    "run_tools",
]

PROTOCOLS: dict[str, type[Provider]] = {
    "anthropic": AnthropicProvider,
    "openai": OpenAIProvider,
    "gemini": GeminiProvider,
    "fake": FakeProvider,
}
"""Wire protocols by name (the ``kind`` of an ``ai.provider``)."""


def make_provider(kind: str, **options: Any) -> Provider:
    """A provider of protocol ``kind`` (see :data:`PROTOCOLS`); ``options`` go to its
    constructor (``api_key``, ``base_url``, ``capabilities``, ``timeout``, …)."""
    try:
        cls = PROTOCOLS[kind]
    except KeyError:
        raise ValueError(f"unknown AI protocol {kind!r}; known: {', '.join(PROTOCOLS)}") from None
    return cls(**options)
