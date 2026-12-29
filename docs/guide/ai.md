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
  Call them inside [`cr.outside()`](services.md#calling-another-service), so that no database
  connection waits for the answer (`ai.llm._complete` does it itself).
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
instead (**Key from environment**, which must start with `MODORA_AI_`).

**Load models** asks the provider for its list of models and adds the chat models it doesn't
run yet, with their context window when the list gives it; a catalogue entry of the same
protocol and id that no provider runs is linked to it instead, keeping its prices. Models that
don't chat (embeddings, images, speech, safety classifiers) are left out, and loading again adds
only what is new. The list costs no tokens and proves the key and the address, so it is the
first step for a new provider: new models have no prices (set them for the usage costs to be
right), and you deactivate the ones Ora should not use. **Test** then sends a short request to
the provider's first active model and shows the answer.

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

## The agent loop

`chat.send(text)` stores the question, checks the budgets, records a run and queues a job;
it returns at once with `{"run_id", "message_id"}`. The job (`ai.run._job_turn`, run by
`modora jobs` workers) runs the turn:

1. **No transaction while the model works.** The worker's own transaction is committed before
   the turn starts. Every step (load the conversation, run a tool, store an answer, push text
   to the browser) opens a cursor, commits and closes it, and the model is called between
   steps. A slow model never holds a lock, on PostgreSQL or SQLite.
2. **Streaming.** Text is pushed to the user's bus channel while the model writes it
   (`ai.chat/delta`, at most four times a second), then `ai.chat/message` once an answer is
   stored, `ai.chat/action` when actions wait for approval and `ai.chat/done` at the end (with
   the outcome and any error).
3. **Tools as the user.** Each tool call runs in a transaction of its own, as the signed-in
   user, through the same entry point as RPC: public methods only, the user's access rules and
   companies. A failing tool is rolled back and its error goes back to the model, which may try
   otherwise.
4. **Approval for changes.** Tools that change data or send something out (`confirm=True`) do
   not run: each call becomes a pending **action** (`ai.action`) with the exact change in words
   (*Acme: Email: info@acme.example → sales@acme.example*). The turn stops with the outcome
   *Waiting for approval*. `action.approve()` or `action.decline()` (the user's own actions
   only) decides it; once every action of the turn is decided, a new job runs the approved
   ones as the user and continues the conversation, telling the model which were declined. A
   new question in the same chat drops the actions still waiting.
5. **Limits and audit.** Each turn stops at `ai.max_steps` model calls (default 20),
   `ai.max_tool_calls` tool calls (30) or `ai.max_turn_seconds` (300), system parameters; the
   budgets are checked before every model call. Every tool call is logged on the run (tool,
   arguments, result or error, duration), and each approved change adds an audit event
   (`sys.audit`, event *Change made by Ora*, `values["via"] == "ai"`).

A failed job is not retried (calling the model again would cost twice): the failure is
recorded on the run and shown to the user.

### Tools

Ora has a small generic set of tools, each run as the user through RPC's entry point:

| Tool | What it does | Approval |
|---|---|---|
| `list_models`, `describe_model` | the models the user may read; a model's fields with their labels, `help` texts, choices and relations | |
| `search_records`, `group_records` | `search_read_spec` and `read_group_spec`, a page of at most 100 records | |
| `find_records`, `read_record` | `name_search`; one record's fields, with its address in the client | |
| `open_record` | the address of a record (or a model's list) for the client to open | |
| `list_attachments`, `read_attachment` | a record's files; a file's text | |
| `create_record`, `update_records`, `delete_records` | `create`, `write`, `unlink` | yes |
| `save_search` | a favourite search for the user (administrators: for everyone) | yes |
| `create_custom_field`, `create_automation_rule` | administrators only: see below | yes |
| `list_actions` | what the user can do with some records: the buttons of their form, actions on selected records, actions made in Settings, messages, activities, rooms, reports | |
| `open_action` | an action that only reads or opens something; a dialog comes back with its fields, what a short list of choices offers, and its buttons | |
| `run_action`, `submit_dialog` | press a button; fill in the dialog `open_action` showed (same model, ids and action) and press one of its buttons. A value the dialog does not take is refused before the user is asked | yes |
| `read_messages` | a record's messages, logged changes, followers and open activities | |
| `print_records` | links to PDF reports | |
| `export_records`, `import_file` | a spreadsheet of records; records from an attached one (tried first) | yes |
| `search_everything`, `open_screen` | the search over all records; any screen of the user's menus | |
| `read_settings`, `change_settings` | administrators only: the settings, without passwords and keys | the change |
| `<model>_<method>` | public methods marked `@api.tool` on models the user may read | with `confirm=True` |

**What the user can do, Ora can do.** `list_actions` reads the user's own screens: a button
hidden for a record, an action for another group or a list action the user has no access for is
not offered, and `run_action` runs nothing that is not. So a new button needs nothing more to be
within Ora's reach. A button that opens a dialog only reads: mark its method `@api.readonly`,
and Ora opens it at once and asks for one approval, for the filled-in dialog. The approval names
the records, the values and whether something is emailed.

A few things stay in the user's own hands: approving what Ora proposes, passwords, two-factor
codes, passkeys, API keys, sessions, calendar feed addresses, webhook secrets, and writing server
scripts. Settings that hold a password or key are neither shown nor changed.

**Building without code.** An administrator can ask for a custom field ("add a loyalty level,
gold or silver, to contacts"), with a formula if it follows from others ("count the people of a
company"), or an automation rule ("when a company is created, set it to
silver"). Both are data, never code: Ora proposes them in words, they are made once approved,
work at once for every user, and are in the audit log. A rule made this way can set values,
call methods marked `@api.automatable`, post a message, plan an activity or ask Ora; it cannot
send data out of the database. Anything more is an [addon](addon-authors.md). Other users'
Ora has none of these tools; it is told that an administrator can make them and says so.

Good `help` texts on fields make Ora better: `describe_model` shows them to the model.

**What Ora never sees.** Fields that are `private`, restricted by `groups=` the user is not
in, or marked `ai=False` are refused in every tool (fields read, domains, orders, groupings,
aggregates, values written, and dotted paths through relations), so their values never reach a
provider. Models the user may not read are not listed and every tool refuses them.

**Methods as tools.** Mark a public method with `@api.tool`; its type hints become the JSON
Schema of the tool's arguments (through msgspec, which also validates the model's arguments)
and its docstring the description:

```python
class Order(models.Model):
    _inherit = "shop.order"

    @api.tool(confirm=True)
    def action_send_reminder(self, days_late: int = 7) -> bool:
        """Email the customers of these orders a payment reminder."""
        ...

    @api.model
    @api.tool()
    def overdue_total(self, currency: str | None = None) -> float:
        """The total of overdue orders."""
        ...
```

Every such method is described to the model in every request. For one that is needed now and
then, use `@api.tool(confirm=True, listed=True)`: it is no tool of its own, but among what
`list_actions` shows for the records, with its arguments. (A listed method marked
`@api.readonly` runs at once.)

A method on records gets an `ids` argument; one marked `@api.model` is called on the model.

**Tools in code.** `AiTool(name, description, parameters, run, confirm=False, preview=None)`
(`modora.addons.ai.tools`): `parameters` is a JSON Schema, `run(env, arguments)` returns a
JSON-friendly value, and `preview(env, arguments)` describes the change of a confirmed tool.
`modora.addons.ai.tools.call(env, model, method, …)` calls a public method as RPC does. Add
tools by extending the `ai.toolbox` model:

```python
from modora.addons.ai.tools import AiTool, call
from modora.orm import api, models


class Toolbox(models.AbstractModel):
    _inherit = "ai.toolbox"

    @api.private
    def _tools(self):
        def late_orders(env, arguments):
            return call(env, "shop.order", "search_read", kwargs={
                "domain": [("state", "=", "confirmed"), ("date", "<", arguments["before"])],
                "fields": ["name", "customer_id", "amount_total"],
            })

        return [*super()._tools(), AiTool(
            "late_orders", "Confirmed orders not delivered before a date (YYYY-MM-DD).",
            {"type": "object", "properties": {"before": {"type": "string"}},
             "required": ["before"]},
            late_orders,
        )]
```

### Documents

Files reach Ora in two ways: sent with a question (`chat.send(text, attachment_ids=[…])`, the
user must be able to read them) or read by a tool (`read_attachment`, which follows the
attached record's access). A model that reads PDFs or images (its catalogue entry says so) gets
the file itself; every other file is sent as its text: PDFs through `pypdf`, spreadsheets and
CSV through the import readers, plain text as is. Texts are extracted once per content and kept
by checksum (`ai.document`); a scheduled action forgets those of deleted files.

### Models per company

A model of the catalogue may name the **companies** whose users Ora runs on it (empty: every
company). A company whose users may not use a model never sends it a request: the default
model is skipped, and a chat set to that model is refused with a clear message.

### Ora in the web client

The **Ask Ora** button in the top bar (or **Ctrl+J**, **⌘J** on a Mac) opens Ora's side panel
on every screen; it stays open while you move around. A question goes with what you have on
screen: the action, the open record, or the rows selected in a list (the panel shows it as
"Sees: …"). Ora reads it with your rights, so a record you may not read is never described.
Answers stream in as they are written, and records Ora mentions are links that open them.

A change Ora proposes shows as a card with the exact change ("Notes: (empty) → Rush
delivery"). **Approve** runs it as you; **Decline** tells Ora it was refused. Once a change is
applied, the lists and forms showing that model reload (a form keeps your unsaved edits). The
history button lists your chats.

**`@Ora` in a chatter.** A message or note that mentions `@Ora` (the name set in the settings)
asks Ora about that record. The answer is posted in the thread as a note by Ora; a change
still waits for approval in the panel, and the note says so. Each user has one chat per
record, so follow-up mentions continue the conversation.

For client code: views report what is on screen through `screen` (`@modora/core`), and
`recordsChanged(models)` / `onRecordsChanged(handler)` tell views to reload. The server side
is `ai.chat.panel()`, `chat.load_chat()` and `chat.send(text, attachment_ids, context)`; the bus
events are `ai.chat/delta`, `message`, `action`, `done` (with the `changed` models) and
`open` on the user's channel.

### Ora in Discuss

With [Discuss](discuss.md) installed too, the module `discuss_ai` installs itself: `@Ora` in a room
answers there. The turn is the asker's (their model, their budget), its tools only read, and they
see what every member of the room may read (the context key `access_audience`). The room's last 30
messages go with the question. The tool `read_room` lets Ora read the user's rooms when asked in
private, for example "what did I miss in General?".

### Testing a turn

`FakeProvider` scripts the model. To run a turn inside a test's transaction, run the agent on
the test's cursor (each step becomes a savepoint):

```python
from modora.addons.ai.agent import Agent

run_id = chat.send("Change Acme's email")["run_id"]
Agent(env.registry, uid, {}, run_id, cursor=env.cr).run()   # "waiting", "done", …
```

## Measuring models: the eval suite

`tools/ai_evals.py` (in the repository) scores model providers on business tasks with the
shop's demo data: questions, edits, extraction, building without code, and safety (instructions
hidden in a record, a request beyond the user's rights). Each task runs the product's own agent
loop, tools and access rules; its result is checked in the database and in the answer, with no
model judging another. The score is the share of tasks whose checks all hold.

```bash
export MODORA_AI_ANTHROPIC_KEY=…        # also MODORA_AI_OPENAI_KEY, MODORA_AI_GEMINI_KEY
uv run python tools/ai_evals.py                                   # every provider with a key
uv run python tools/ai_evals.py --target anthropic:claude-haiku-5-5 --repeat 3
uv run python tools/ai_evals.py --target openai:qwen3@http://localhost:8080/v1 --only edits
uv run python tools/ai_evals.py --target reference --min-score 1  # no model: checks the suite
```

The report has one row per provider (score, score per category, tokens, cost, time) and why
each failed task failed; `--json` keeps every answer and tool call. Calls to a vendor's API are
billed. The `Evals` workflow runs the suite every night, outside the main CI, for the providers
whose key is a secret of the repository.

A local model works through any OpenAI-compatible server. On a machine without a GPU, turn
the model's thinking off (llama.cpp: `llama-server --jinja --reasoning off`): a 4B model then
takes minutes per task instead of a quarter of an hour.

To add a task, add a `Task` to `tools/ai_eval_tasks.py` with its checks and its reference
solution; `tests/test_ai_evals.py` then proves that the tools can do it, that the checks
accept the solution, and that an assistant that does nothing fails it.

## Ora on many records

### In automation rules

An automation rule's **Ask Ora** action works on the rule's records in batches, one call to the
model per *records per request* (25 by default), with the **fast** model of the settings:

| Task | What Ora answers | What is written |
|---|---|---|
| Classify into a field | one of the choices of a selection field (or yes/no for a boolean) | the field, one `write` per class |
| Fill fields | a value per field (text, number, yes/no, date, choice), or nothing | the values given |
| Summarise | a short summary | a text field, or a note in the chatter |

*Read fields* are what Ora sees of each record (its name if empty); *Instructions* say what to
do in your words. The action runs **as its user** (*Run as*, by default whoever made it): Ora
reads only the records and fields that user may read, writes with the user's rights, and every
call counts against the user's and the company's budgets and shows in AI › Usage. Fields marked
`ai=False` cannot be read.

Every answer is checked against the JSON Schema the model was asked for before anything is
written: a wrong choice, a date that is no date or a missing record is skipped, and the run is
logged as *partly done* with the reason. When a budget runs out mid-way, the records done so far
keep their values and the rest are listed as left.

### In code

`records.ai_extract(schema, sources, instructions=None, batch_size=25)` asks about each
record and returns its checked answer, or `None`. The schema is a JSON Schema object or a
`msgspec.Struct`:

```python
import msgspec


class Lead(msgspec.Struct):
    budget: float | None
    decision_date: str | None  # YYYY-MM-DD


answers = emails.ai_extract(Lead, ["subject", "body"],
                            instructions="What budget and decision date does the sender give?")
for email in emails:
    if answer := answers[email.id]:
        email.write({"budget": answer["budget"]})
```

It runs with the current user's rights and budgets, like the action, and raises `UserError`
when the budget is used up (or the model fails) before any answer came back.
`modora.ai.schema.errors(value, schema)` is the checker used for the answers.

## External agents: `/mcp`

The `ai` addon serves Ora's tools to external agents (desktop assistants, IDEs, other agent
frameworks) at **`/mcp`**, a Model Context Protocol server over Streamable HTTP. Point the
agent at `https://<your server>/mcp` with an API key as a bearer token:

```json
{
  "mcpServers": {
    "modora": {
      "type": "http",
      "url": "https://erp.example.com/mcp",
      "headers": { "Authorization": "Bearer modora_..." }
    }
  }
}
```

The key's user must be allowed to use the assistant, and every tool runs with that user's
rights: the same tools as Ora, the same refusals (models the user may not read, fields marked
`ai=False`). The key's **scope** applies:

* a **read-only** key is offered the read-only tools only, and a call to any other is refused
  ("This API key may only read");
* a key limited to some **models** may use only those (`list_models` lists only them).

Each tool is annotated `readOnlyHint`, and changes `destructiveHint` (updates and deletes:
yes; creating records: no), so the agent can ask its user before running them. Changes made
through `/mcp` run at once (there are no approval cards for an external agent) and are recorded
in the audit log as `MCP: <tool>`. Prefer read-only keys for agents that only answer
questions.

The server is stateless: each `POST` carries one JSON-RPC message (`initialize`, `ping`,
`tools/list`, `tools/call`) and gets a JSON answer; there is no server-to-client stream, so
`GET` answers 405. Requests from a web page on another site (an `Origin` header that is not the
server's) are refused.

