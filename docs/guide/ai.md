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

## The `ai` addon

Install `ai` (Settings > General > AI assistant, or `modora db init -i ai`). It adds the **AI**
app: chats with Ora for its users, and for AI managers (administrators included) the
providers, the model catalogue, budgets and usage.

### Providers and models

An **AI provider** (`ai.provider`) is where models run: its protocol (Anthropic, OpenAI-compatible,
Gemini, or scripted for tests), an optional base URL (a server of your own, such as a local
OpenAI-compatible one), and the company that may use it (empty: every company). The API key is
write-only: type it in the form and it is stored, never shown again, and hidden from every
read, search and export. To keep keys out of the database, name a server environment variable
instead (**Key from environment**, which must start with `MODORA_AI_`). **Test** sends a short
request to the provider's first model and shows the answer.

The **model catalogue** (`ai.llm`) ships with the current Anthropic and OpenAI models, their
context windows and list prices (US dollars per million tokens, input, output, cached input and
cache writes) and what they accept (tools, images, PDFs, structured output, prompt caching).
The records are data: correct a price, add a model of your own server, or deactivate one. A
model without a provider runs on the first active provider of its protocol for the company.
Settings > AI chooses the default model per purpose: **Assistant model** (conversations and
agent work) and **Quick tasks model** (titles, classification, extraction).

Code calls a model through the catalogue, so budgets apply and the usage is recorded:

```python
llm = env["ai.llm"]._for_purpose("fast")
response = llm._complete(Request(llm.model_id, [Message.user("Summarise: …")]), purpose="fast")
```

### Chats, usage and budgets

* **Chats** (`ai.chat`, `ai.chat.message`) belong to the user who started them. No one else
  reads them, administrators included (only superuser code does).
* Every call to a model is a **run** (`ai.run`): user, company, model, input, output and cached
  tokens, cost from the catalogue prices, duration, tool calls and outcome. Users see their own
  runs under AI > Usage, and AI managers see everyone's.
* **Budgets** (`ai.budget`) cap tokens or cost (US dollars) per day or month, for one user or
  for a whole company (every user's runs together). They are checked before each call, from
  the runs of the current day or month (UTC), in two queries. A user over budget gets a clear
  message, for example *Your AI budget for this month is used up (12,400 of 10,000 tokens).
  Ask an AI manager to raise it, or try again next month.*
* Settings > AI also sets Ora's display name (the name of the bot user `ai.user_ora`), whether
  every internal user may ask Ora (off: only members of **AI / User**), and how long usage and
  chats are kept (runs: 400 days by default; chats: kept until a retention is set). Two
  scheduled actions delete what is older.
* **Privacy:** a removed user's chats go with them, while the runs stay (without the user) so
  company budgets still count them. Erasing a contact's personal data (Contacts > Erase personal
  data) also removes their names and addresses from everyone's chats.
