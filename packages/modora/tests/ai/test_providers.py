# SPDX-License-Identifier: Apache-2.0
"""PLAN P12.2: the provider layer. One conversation with two tool calls runs through the three
wire protocols (replayed HTTP exchanges: the requests must match the recorded ones byte for
value, the responses are the recorded streams) and through the fake provider."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx2 as httpx
import pytest

from modora.ai import (
    Capabilities,
    Document,
    FakeProvider,
    Image,
    Message,
    ProviderError,
    Reasoning,
    Request,
    Text,
    TextDelta,
    Tool,
    ToolCall,
    ToolCallEvent,
    ToolResult,
    make_provider,
    run_tools,
)
from modora.ai.base import prepare

CASSETTES = Path(__file__).with_name("cassettes")
QUESTION = "How much is order S00042 in euros?"
ANSWER = "Order S00042 comes to 110.40 EUR."
TOOLS = [
    Tool("find_order", "Find a sales order by its reference.",
         {"type": "object", "properties": {"reference": {"type": "string"}},
          "required": ["reference"]}),
    Tool("convert_currency", "Convert an amount between currencies.",
         {"type": "object", "properties": {"amount": {"type": "number"},
                                           "source": {"type": "string"},
                                           "target": {"type": "string"}},
          "required": ["amount", "source", "target"]}),
]  # fmt: skip
HANDLERS = {
    "find_order": lambda a: {"id": 42, "reference": a["reference"], "amount_total": 120.0,
                             "currency": "USD"},
    "convert_currency": lambda a: {"amount": round(a["amount"] * 0.92, 2),
                                   "currency": a["target"]},
}  # fmt: skip
KEYS = {"anthropic": "sk-test", "openai": "sk-test", "gemini": "g-test"}


def _request(model: str) -> Request:
    return Request(model, [Message.user(QUESTION)], system="You answer questions about the shop.",
                   tools=TOOLS, max_tokens=1024)  # fmt: skip


def _replaying(name: str) -> tuple[Any, list[dict[str, Any]], str]:
    cassette = json.loads((CASSETTES / f"{name}_two_tools.json").read_text(encoding="utf-8"))
    exchanges = list(cassette["exchanges"])

    def handler(request: httpx.Request) -> httpx.Response:
        assert exchanges, "more requests than recorded"
        exchange = exchanges.pop(0)
        assert request.method == exchange["method"]
        assert str(request.url) == exchange["url"]
        for header, value in exchange["headers"].items():
            assert request.headers[header] == value
        assert json.loads(request.content) == exchange["request"]
        recorded = exchange["response"]
        return httpx.Response(recorded["status"], headers=recorded["headers"],
                              content=recorded["body"].encode())  # fmt: skip

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = make_provider(name, api_key=KEYS[name], client=client)
    return provider, exchanges, cassette["model"]


@pytest.mark.parametrize("name", ["anthropic", "openai", "gemini"])
def test_two_tool_calls_through_each_protocol(name):
    provider, left, model = _replaying(name)
    result = run_tools(provider, _request(model), HANDLERS)
    assert not left
    assert result.steps == 3
    assert result.response.text == ANSWER
    assert result.response.stop_reason == "end"
    calls = [p for m in result.messages for p in m.parts if isinstance(p, ToolCall)]
    assert [c.name for c in calls] == ["find_order", "convert_currency"]
    assert calls[1].arguments == {"amount": 120.0, "source": "USD", "target": "EUR"}
    assert result.usage.output_tokens > 0 and result.usage.cache_read_tokens > 0


@pytest.mark.parametrize("name", ["anthropic", "openai", "gemini"])
def test_streaming_events(name):
    provider, _left, model = _replaying(name)
    events = list(provider.stream(_request(model)))
    calls = [e.call for e in events if isinstance(e, ToolCallEvent)]
    assert [c.name for c in calls] == ["find_order"]
    assert calls[0].arguments == {"reference": "S00042"}
    response = events[-1].response  # type: ignore[union-attr]
    assert response.stop_reason == "tool_calls" and response.tool_calls == calls


def test_anthropic_reasoning_is_replayed_and_usage_read():
    provider, _left, model = _replaying("anthropic")
    response = provider.complete(_request(model))
    reasoning = [p for p in response.message.parts if isinstance(p, Reasoning)]
    assert reasoning[0].data == {"type": "thinking", "thinking": "", "signature": "sig-toolu_01"}
    assert response.usage.input_tokens == 350 and response.usage.cache_read_tokens == 300
    assert response.usage.output_tokens == 40
    # another protocol never sees it
    other = prepare(Request("m", [response.message]), Capabilities(), "openai")
    assert not any(isinstance(p, Reasoning) for p in other.messages[0].parts)


def test_two_tool_calls_through_the_fake_provider():
    provider = FakeProvider([
        ToolCall("c1", "find_order", {"reference": "S00042"}),
        ToolCall("c2", "convert_currency", {"amount": 120.0, "source": "USD", "target": "EUR"}),
        ANSWER,
    ])  # fmt: skip
    result = run_tools(provider, _request("fake-model"), HANDLERS)
    assert result.response.text == ANSWER and result.steps == 3
    last = provider.requests[-1].messages
    assert isinstance(last[-1].parts[0], ToolResult)
    assert json.loads(last[-1].parts[0].content) == {"amount": 110.4, "currency": "EUR"}
    streamed = [e.text for e in FakeProvider(["a b c"]).stream(_request("m"))
                if isinstance(e, TextDelta)]  # fmt: skip
    assert "".join(streamed) == "a b c" and len(streamed) == 3


def test_fake_script_as_json_with_conditions():
    provider = FakeProvider([
        {"when": "weather", "text": "Sunny."},
        {"tool": "find_order", "arguments": {"reference": "S1"}, "usage": {"output_tokens": 7}},
        {"text": "Done."},
    ])  # fmt: skip
    first = provider.complete(Request("m", [Message.user("Find S1")]))
    assert first.tool_calls[0].name == "find_order" and first.usage.output_tokens == 7
    assert provider.complete(Request("m", [Message.user("And the weather?")])).text == "Sunny."
    assert provider.complete(Request("m", [Message.user("ok")])).text == "Done."
    with pytest.raises(ProviderError):
        provider.complete(Request("m", [Message.user("more")]))


# ---------------------------------------------------------------- retries and errors
def _scripted(name: str, responses: list[Any], **options: Any) -> tuple[Any, list[float]]:
    waits: list[float] = []
    queue = list(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = make_provider(name, api_key="k", client=client, sleep=waits.append, **options)
    return provider, waits


def _ok_text(text: str) -> httpx.Response:
    chunk = {"choices": [{"index": 0, "delta": {"content": text}, "finish_reason": "stop"}]}
    body = f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n"
    return httpx.Response(200, content=body.encode())


def test_rate_limits_and_overload_are_retried():
    provider, waits = _scripted("openai", [
        httpx.Response(429, headers={"retry-after": "2"}, json={"error": {"message": "slow"}}),
        httpx.Response(529, json={"error": {"message": "overloaded"}}),
        httpx.ConnectError("refused"),
        _ok_text("fine"),
    ], backoff=0.5)  # fmt: skip
    assert provider.complete(Request("m", [Message.user("hi")])).text == "fine"
    assert waits[0] == 2.0
    assert 0.5 <= waits[1] <= 1.6 and 1.0 <= waits[2] <= 3.1  # back-off with jitter


def test_errors_that_retrying_cannot_fix():
    provider, waits = _scripted("anthropic", [
        httpx.Response(400, json={"type": "error",
                                  "error": {"type": "invalid_request_error", "message": "bad"}}),
    ])  # fmt: skip
    with pytest.raises(ProviderError, match="HTTP 400: bad") as caught:
        provider.complete(Request("m", [Message.user("hi")]))
    assert caught.value.status == 400 and not caught.value.retryable and waits == []
    provider, waits = _scripted("gemini", [httpx.Response(503, json=[{"error": {"message": "x"}}])]
                                * 3, max_retries=2)  # fmt: skip
    with pytest.raises(ProviderError, match="HTTP 503") as caught:
        provider.complete(Request("m", [Message.user("hi")]))
    assert caught.value.retryable and len(waits) == 2


def test_a_missing_model_is_named():
    provider, _waits = _scripted("openai", [httpx.Response(404, text="404 page not found")],
                                 base_url="https://llm.example/v1 ")  # fmt: skip
    assert provider.base_url == "https://llm.example/v1"
    with pytest.raises(ProviderError) as caught:
        provider.complete(Request("acme/coder-15b", [Message.user("hi")]))
    assert str(caught.value) == (
        "openai: HTTP 404: 404 page not found (no chat model 'acme/coder-15b' at "
        "https://llm.example/v1: check the base URL and the model id, and deactivate models "
        "that are not chat models)"
    )
    assert caught.value.status == 404 and not caught.value.retryable


def test_error_inside_an_anthropic_stream():
    body = ('event: error\ndata: {"type": "error", "error": {"type": "overloaded_error", '
            '"message": "Overloaded"}}\n\n')  # fmt: skip
    provider, _waits = _scripted("anthropic", [httpx.Response(200, content=body.encode())])
    with pytest.raises(ProviderError, match="Overloaded") as caught:
        provider.complete(Request("m", [Message.user("hi")]))
    assert caught.value.retryable


# ---------------------------------------------------------------- payloads
SCHEMA = {"type": "object", "properties": {"label": {"type": "string"}}, "required": ["label"]}


def test_structured_output_and_documents_per_protocol():
    message = Message.user(
        Image(b"\x89PNG", "image/png"),
        Document(b"%PDF-1", "application/pdf", "order.pdf"),
        "Classify",
    )
    request = Request("m", [message], output_schema=SCHEMA, temperature=0.2)
    anthropic = make_provider("anthropic").payload(request)  # type: ignore[attr-defined]
    assert anthropic["output_config"] == {"format": {"type": "json_schema", "schema": SCHEMA}}
    assert [b["type"] for b in anthropic["messages"][0]["content"]] == ["image", "document",
                                                                        "text"]  # fmt: skip
    assert "temperature" not in anthropic
    openai = make_provider("openai", base_url="http://localhost:8080/v1").payload(request)  # type: ignore[attr-defined]
    assert openai["response_format"]["json_schema"]["schema"] == SCHEMA
    assert openai["max_tokens"] == 8192 and openai["temperature"] == 0.2
    assert [c["type"] for c in openai["messages"][0]["content"]] == ["image_url", "file", "text"]
    gemini = make_provider("gemini").payload(request)  # type: ignore[attr-defined]
    assert gemini["generationConfig"]["responseJsonSchema"] == SCHEMA
    assert gemini["contents"][0]["parts"][0]["inlineData"]["mimeType"] == "image/png"


def test_structured_output_is_parsed():
    provider = FakeProvider(['```json\n{"label": "invoice"}\n```'])
    response = provider.complete(Request("m", [Message.user("x")], output_schema=SCHEMA))
    assert response.output == {"label": "invoice"}


# ---------------------------------------------------------------- fallbacks
def test_fallbacks_for_missing_capabilities():
    plain = Capabilities(tools=False, images=False, pdf=False, structured_output=False)
    provider = FakeProvider(
        ['{"tool_calls": [{"name": "find_order", "arguments": {"reference": "S1"}}]}',
         '{"label": "ok"}'],
        capabilities=plain,
    )  # fmt: skip
    message = Message.user(
        Image(b"img", "image/png"),
        Document(b"%PDF", "application/pdf", "a.pdf", text="Total: 12"),
        Document(b"%PDF", "application/pdf", "b.pdf"),
        "Question",
    )
    events = list(provider.stream(Request("m", [message], system="Base.", tools=TOOLS)))
    sent = provider.requests[0]
    assert not sent.tools and "find_order" in (sent.system or "") and "Base." in (sent.system or "")
    texts = [p.text for p in sent.messages[0].parts if isinstance(p, Text)]
    assert "cannot read images" in texts[0] and "Total: 12" in texts[1]
    assert "could not be extracted" in texts[2]
    assert not any(isinstance(e, TextDelta) for e in events)  # the JSON is not shown
    response = events[-1].response  # type: ignore[union-attr]
    assert response.stop_reason == "tool_calls"
    assert response.tool_calls[0].name == "find_order"
    # the call and its result go back as text
    history = [message, response.message,
               Message("user", [ToolResult("call_0", "find_order", '{"id": 1}')])]  # fmt: skip
    answer = provider.complete(Request("m", history, output_schema=SCHEMA))
    second = provider.requests[1]
    assert "JSON Schema" in (second.system or "") and second.output_schema is None
    assert "tool_calls" in second.messages[1].parts[0].text  # type: ignore[union-attr]
    assert "result of find_order" in second.messages[2].parts[0].text  # type: ignore[union-attr]
    assert answer.output == {"label": "ok"}


def test_prompt_caching_only_where_supported():
    request = Request("m", [Message.user("x")], system="S", tools=TOOLS)
    assert prepare(request, Capabilities(prompt_caching=True), "anthropic").cache
    assert not prepare(request, Capabilities(prompt_caching=False), "anthropic").cache
    payload = make_provider("anthropic").payload(prepare(request, Capabilities(), "anthropic"))  # type: ignore[attr-defined]
    assert "cache_control" not in payload["system"][0]


def test_unknown_protocol():
    with pytest.raises(ValueError, match="unknown AI protocol"):
        make_provider("telepathy")


# ---------------------------------------------------------------- lists of models
def _listing(kind: str, pages: list[dict[str, Any]], seen: list[httpx.Request]) -> Any:
    """A provider whose GETs answer ``pages`` in turn (and whose requests land in ``seen``)."""

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=pages[len(seen) - 1])

    client = httpx.Client(transport=httpx.MockTransport(handler))
    return make_provider(kind, api_key=KEYS[kind], client=client)


def test_openai_lists_its_models_and_tells_chat_models_apart():
    seen: list[httpx.Request] = []
    provider = _listing("openai", [{"object": "list", "data": [
        {"id": "gpt-5.4-mini", "object": "model", "owned_by": "openai"},
        {"id": "text-embedding-4", "object": "model"},
        {"id": "acme/vision-guard-2b", "object": "model"},
        {"id": "acme/chat-70b", "context_length": 131072},
        {"object": "model"},  # no id: left out
        {"id": "acme/router-1", "supported_endpoints": ["/v1/decisions"]},
        {"id": "acme/omni-2", "supported_endpoints": ["/v1/chat/completions", "/v1/responses"]},
        {"id": "acme/qa-1b", "model_type": "embedding"},
        {"id": "bigcode/starcoder2-15b"},
    ]}], seen)  # fmt: skip
    found = provider.models()
    assert [(m.id, m.chat) for m in found] == [
        ("gpt-5.4-mini", True), ("text-embedding-4", False), ("acme/vision-guard-2b", False),
        ("acme/chat-70b", True), ("acme/router-1", False), ("acme/omni-2", True),
        ("acme/qa-1b", False), ("bigcode/starcoder2-15b", False),
    ]  # fmt: skip
    assert found[3].context_window == 131072 and found[0].context_window is None
    assert str(seen[0].url) == "https://api.openai.com/v1/models"
    assert seen[0].method == "GET" and seen[0].headers["authorization"] == "Bearer sk-test"


def test_anthropic_lists_its_models_page_by_page():
    seen: list[httpx.Request] = []
    provider = _listing("anthropic", [
        {"data": [{"id": "claude-opus-5-5", "display_name": "Claude Opus 5.5",
                   "max_input_tokens": 1000000, "max_tokens": 128000}],
         "has_more": True, "last_id": "claude-opus-5-5"},
        {"data": [{"id": "claude-haiku-5-5", "display_name": "Claude Haiku 5.5"}],
         "has_more": False, "last_id": "claude-haiku-5-5"},
    ], seen)  # fmt: skip
    found = provider.models()
    assert [(m.id, m.name) for m in found] == [
        ("claude-opus-5-5", "Claude Opus 5.5"),
        ("claude-haiku-5-5", "Claude Haiku 5.5"),
    ]
    assert found[0].context_window == 1000000 and found[0].max_output == 128000
    assert found[1].max_output is None
    assert seen[0].url.params["limit"] == "1000" and "after_id" not in seen[0].url.params
    assert seen[1].url.params["after_id"] == "claude-opus-5-5"
    assert seen[0].headers["x-api-key"] == "sk-test" and "anthropic-version" in seen[0].headers


def test_gemini_lists_its_models_page_by_page():
    seen: list[httpx.Request] = []
    provider = _listing("gemini", [
        {"models": [{"name": "models/gemini-3.7-flash", "displayName": "Gemini 3.7 Flash",
                     "inputTokenLimit": 1048576, "outputTokenLimit": 65536,
                     "supportedGenerationMethods": ["generateContent", "countTokens"]}],
         "nextPageToken": "p2"},
        {"models": [{"name": "models/text-embedding-005",
                     "supportedGenerationMethods": ["embedContent"]},
                    # generateContent, but speech, images or music: not chat models
                    {"name": "models/gemini-2.5-flash-preview-tts",
                     "supportedGenerationMethods": ["countTokens", "generateContent"]},
                    {"name": "models/gemini-3.1-flash-image",
                     "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/lyria-3.5", "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemma-4-31b-it",
                     "supportedGenerationMethods": ["generateContent"]}]},
    ], seen)  # fmt: skip
    found = provider.models()
    assert [(m.id, m.chat) for m in found] == [
        ("gemini-3.7-flash", True),
        ("text-embedding-005", False),
        ("gemini-2.5-flash-preview-tts", False),
        ("gemini-3.1-flash-image", False),
        ("lyria-3.5", False),
        ("gemma-4-31b-it", True),
    ]
    assert found[0].context_window == 1048576 and found[0].max_output == 65536
    assert seen[1].url.params["pageToken"] == "p2"
    assert seen[0].headers["x-goog-api-key"] == "g-test"


def test_listing_models_fails_clearly():
    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "Incorrect API key provided."}})

    client = httpx.Client(transport=httpx.MockTransport(refuse))
    with pytest.raises(ProviderError, match="HTTP 401: Incorrect API key"):
        make_provider("openai", api_key="bad", client=client).models()
    seen: list[httpx.Request] = []
    with pytest.raises(ProviderError, match="no 'data'"):
        _listing("openai", [{"models": []}], seen).models()


def test_the_fake_provider_lists_its_models():
    assert [m.id for m in FakeProvider().models()] == ["scripted"]
    named = FakeProvider(capabilities={"fake-1": Capabilities(), "*": Capabilities()})
    assert [m.id for m in named.models()] == ["fake-1"]
