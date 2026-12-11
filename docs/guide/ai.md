# AI: the assistant Ora

Modora's assistant **Ora** acts with the signed-in user's rights only: it reaches what that
user reaches through the API, and it changes data or sends anything out only after the user
approves. This guide covers the provider layer first; the `ai` addon, the agent loop and the
client panel build on it.

## Providers

`modora.ai` talks to models without vendor SDKs. Three wire protocols are written on `httpx2`:

| Protocol | Speaks to |
|---|---|
| `anthropic` | the Anthropic Messages API |
| `openai` | OpenAI Chat Completions and, with `base_url`, every OpenAI-compatible server (local models included) |
| `gemini` | Google's Gemini `generateContent` |
| `fake` | nothing: a scripted provider for tests |

```python
from modora.ai import Message, Request, Tool, make_provider, run_tools

provider = make_provider("openai", base_url="http://localhost:8080/v1", api_key=None)
find = Tool("find_order", "Find a sales order by its reference.",
            {"type": "object", "properties": {"reference": {"type": "string"}},
             "required": ["reference"]})
result = run_tools(
    provider,
    Request("qwen2.5", [Message.user("What is the total of S00042?")], tools=[find]),
    {"find_order": lambda args: {"reference": args["reference"], "total": 120.0}},
)
print(result.response.text, result.usage)
```

* **Messages** hold parts: `Text`, `Image`, `Document` (a PDF, or any file with extracted
  `text`), `ToolCall`, `ToolResult` and `Reasoning` (a provider's reasoning block, replayed to
  the same protocol and dropped for others).
* **Requests** carry `system`, `tools` (JSON Schema), `max_tokens`, `temperature` and
  `output_schema` (structured output: read `response.output`). `provider.stream(request)`
  yields `TextDelta` and `ToolCallEvent` events, then `Finished` with the response;
  `provider.complete(request)` returns the response.
* **Usage** counts input, output and cached tokens (`cache_read_tokens`,
  `cache_write_tokens`).
* **Capabilities** say what a model accepts (`tools`, `images`, `pdf`, `structured_output`,
  `prompt_caching`), per model id: `make_provider("openai", base_url=…,
  capabilities={"*": Capabilities(pdf=False, structured_output=False)})`. When one is missing
  the layer falls back: images and PDFs become text (a document's extracted `text`), the
  output schema and the tools are described in the system prompt and parsed from the answer,
  and nothing is marked cacheable.
* **Caching:** the system prompt and the tools come first in every request and are marked
  cacheable where the protocol supports it (Anthropic); OpenAI and Gemini cache long prefixes
  by themselves. Keep both stable between the calls of a conversation.
* **Retries:** rate limits (429), overload (529), timeouts, server errors and network errors
  are tried again with exponential back-off, or after the `Retry-After` the provider asks for;
  other errors raise `ProviderError` at once.

### Tests

`FakeProvider(script)` answers from a list: a text, a `ToolCall` (or a list), a `Message`,
a `Response`, a callable of the request, or a mapping such as
`{"tool": "find_order", "arguments": {...}}` (scripts kept as JSON; `"when": "text"` picks a
step by the user's last message). It keeps every request in `provider.requests`.

To check a local OpenAI-compatible server by hand (llama.cpp's `llama-server --jinja`, vLLM,
Ollama …), run the same two-tool conversation the protocol tests replay:

```bash
uv run python tools/ai_check.py --base-url http://localhost:8080/v1 --model qwen2.5
```
