# Modora Architecture

> **Status:** 0.4 is implemented (PLAN P0–P30): the database layer, the ORM core (§4), the module system (§5, §7), views (§6), the HTTP server with sessions, RPC, REST and file transfer (§3.1, §8), the platform services (§9), the React client (§10) and the built-in addons, from contacts, mail and the agenda to team chat (§9.9), the assistant Ora (§9.8), the studio (§6.6), the CRM (§5.8), the catalogue (§5.9), sales (§5.10), connections (§5.11), purchasing and approvals (§5.12, §5.13). Measured numbers are in [`docs/benchmarks.md`](docs/benchmarks.md). What was built, and what comes next, is in [`PLAN.md`](PLAN.md).

---

## 1. What Modora is

Modora is a **100% open-source Python framework for business applications**. Its center is an ORM and a module system built on the patterns that many business-app developers like:

- models declared as Python classes with typed fields
- **modules that extend each other's models** (`_inherit`) without forking them
- **recordsets** and an environment (`self.env["model.name"]`)
- **computed fields with declared dependencies** (`@api.depends`), constraints, onchange
- **domains** for queries, **commands** for relational writes, **external IDs** for data
- installable **modules with a manifest and dependencies**
- **views defined in Python**, next to the model, and inheritable the same way models are

Modora is an **independent implementation**. It contains no code, data, schema or model names from any other framework, and it is not a port of, or compatible with, any existing product. Everything is designed and named by Modora.

```
 Developer writes:   models (Python)  ·  views (Python ui.*)  ·  data (Python/CSV)  ·  optional React widgets
 Modora provides:    ORM · registry · module loader · RPC/REST · React client · jobs · reports · CLI
 Runtime:            Granian (Rust) · Starlette · SQLAlchemy Core · psycopg 3 / sqlite3 · orjson (Rust) · Typst (Rust)
```

### Design principles
| # | Principle | Consequence |
|---|---|---|
| P1 | **Familiar ORM and modularity** | `_name`, `_inherit`, fields, recordsets, `env`, `@api.depends`, domains, manifests: the patterns developers already know. |
| P2 | **Independent and clean-room** | Written from scratch. Concepts and public patterns are fine; copying code, tests, data or docs from other projects is not (§1.1). |
| P3 | **Batch first, DB first** | Every ORM primitive works on recordsets with O(1) queries per batch. Aggregation and JSON building are pushed to SQL. |
| P4 | **Compile at install, not per request** | Views, view expressions, access domains and dependency trees are compiled once and cached. |
| P5 | **Rust underneath, never in front** | Developers only write Python. Rust is used through existing libraries and an optional speedups crate with Python fallbacks. |
| P6 | **No extra services** | PostgreSQL or SQLite is the only dependency. The job queue, cron, bus and sessions live in the DB. |

### 1.1 License and clean-room policy
- **License: [Apache-2.0](LICENSE)** for everything in the Modora organisation: core, first-party addons, frontend and speedups. It was chosen over MIT for its explicit patent grant and contribution terms, which matter as companies adopt and contribute to the project. No open-core split, no "enterprise" edition.
- **Clean-room rule:** contributors **must not copy** code, tests, data files, schema definitions, model or table names, or documentation text from other frameworks (in particular LGPL or proprietary ones). Re-implementing well-known *concepts and API patterns* is fine.
- Contributions are signed off under the **DCO** (`Signed-off-by:`), and third-party dependencies must use an OSI-approved license (checked in CI).

---

## 2. Technology stack

| Layer | Choice | Why (evidence in §12) |
|---|---|---|
| Language | Python **≥ 3.13** (CI: 3.13, 3.14, 3.14t) | Modern typing; ready for free-threading |
| Package / env | **uv** (workspace), hatchling build backend | Fast installs, lockfile, workspaces |
| HTTP server | **Granian** (prod) / **Uvicorn** (dev reload) | Rust HTTP core; both verified on Windows |
| Web toolkit | **Starlette** (ASGI) + Modora `@route` controllers | Small; Modora owns the request lifecycle |
| ORM | **Modora ORM**, original implementation | §4 |
| Query building / dialects | **SQLAlchemy Core** (expressions, engine, pool, `Inspector`, DDL), **never** SQLAlchemy ORM | SQLAlchemy ORM measured at 7× slower reads and ~34× slower inserts than raw |
| Drivers | **psycopg 3** (C impl) / stdlib **sqlite3** | Fast, maintained |
| JSON | **orjson** (Rust); **msgspec** for payload validation | 5× faster than stdlib `json`. Used through `modora.tools.json`, which falls back to stdlib `json` where orjson is unavailable (free-threaded builds) |
| Passwords | **argon2-cffi** (Argon2id, RFC 9106 parameters) | Memory-hard hashing; outdated hashes are replaced at login |
| XML/XPath | **lxml** (internal view-inheritance engine) | 180 xpath inheritances in 13 ms |
| View expressions | A small, safe expression language (`invisible="state != 'draft'"`) parsed into a JSON AST at install | Same evaluator on server and client; no `eval` |
| Templates | **minijinja** (Rust) | Mail bodies and HTML report previews |
| PDF | **Typst** (Rust wheel) default; WeasyPrint / Chromium as optional plugins | 86 ms for a 500-row report; WeasyPrint needs Pango (failed on Windows) |
| Jobs / cron / bus | **Built-in DB queue**: PG `SKIP LOCKED` + `LISTEN/NOTIFY`; SQLite polling | No Redis or RabbitMQ; Procrastinate is an optional adapter for PG |
| CLI | **Typer** | Typed subcommands |
| Frontend | **React 19 + TypeScript + Vite + TanStack Query/Table/Virtual/Router + Radix UI** | Metadata-driven views, virtualized lists |
| i18n | Babel + gettext `.po`; translated columns stored as JSON | Standard tooling |
| Speedups | **PyO3 + maturin** crate `modora-speedups` (optional, later phase) | Only for measured batch-level hot spots |
| Quality | ruff, pytest, pyright (basic), `assertQueryCount`, CI benchmarks | "Performant" is only real if CI measures it |
| Docs | **Sphinx** + MyST Markdown + Furo theme, autodoc for the Python API (`docs/`, the `docs` dependency group) | Markdown pages, an API reference from the docstrings, mature and BSD/MIT licensed; built with warnings as errors in CI and published to GitHub Pages |

---

## 3. System overview

```mermaid
flowchart LR
    subgraph Client
        R[React SPA<br/>view interpreter + widget registry]
        X[External apps<br/>RPC / REST]
    end
    subgraph Server["modora run (Granian workers)"]
        S[Starlette app]
        MW[Middleware<br/>db select · session · locale]
        C[Controllers @route]
        RPC[RPC + REST dispatch]
        ENV[Environment<br/>cr · uid · context · su]
        ORM[ORM<br/>registry · recordsets · cache · compute]
        SA[SQLAlchemy Core<br/>dialect: PG / SQLite]
    end
    subgraph Workers["modora jobs"]
        J[Job & cron workers]
    end
    DB[(PostgreSQL / SQLite)]
    FS[(File store)]

    R -- HTTP/JSON, WebSocket --> S
    X -- HTTPS bearer --> S
    S --> MW --> C & RPC --> ENV --> ORM --> SA --> DB
    ORM --> FS
    J --> ENV
    DB -. LISTEN/NOTIFY .-> J & S
```

### 3.1 Request lifecycle
```
Granian ─► Starlette ─► Server.endpoint (modora.http.server)
             1. choose the database: X-Modora-Database header · ?db= · modora_db cookie ·
                the configured database · the only one matching dbfilter; get its Registry
             2. match the path among the @route endpoints of the installed modules
             3. read the body (max_request_size; JSON routes take application/json only)
         ─► run_in_threadpool( handle )                     ← the ORM is synchronous
             with registry.cursor() as cr:                  ← one transaction per request
                 authenticate: Authorization: Bearer <API key> | modora_session cookie
                               (+ X-CSRF-Token on unsafe methods) | public user;
                               verified credentials are cached per process (below)
                 env = Environment(cr, uid, {lang, tz, session choices})
                 result = endpoint(**path, query and body parameters)
                 response = encode(result)                  ← orjson, or DB-built JSON bytes
             # commit; rollback on error; serialization failures and lock timeouts run the
             # whole request again (5 retries, random backoff), then answer 409; on SQLite a
             # retry takes the write lock first (BEGIN IMMEDIATE), so it cannot lose again
```
Each request starts by reading the rows of `sys_registry_signal` in its transaction (one query): the registry sequence (modules changed elsewhere: rebuild), the access stamp (§4.9) and the session stamp. A session token or API key is checked in one query (session or key, joined with its user) and the result, a `Credential` (user, language, timezone, session context, expiry), is cached per process while the session stamp is unchanged; changing or deleting a session or an API key, and changing a user's `active`, `lang` or `tz` or deleting a user, bump the stamp at commit. Pushing a session's expiry back (at most hourly) bumps nothing: that entry is read again. Pooled PostgreSQL connections are pinged only after 30 s unused; a request whose first statement finds its connection lost (a database restart) runs again on a new one.

**Connections** (P20.3). Each process has one pool per database: `db_pool_size` (10) connections stay open once they were needed, `db_pool_overflow` (5) more come and go (opening one costs about 35 ms of CPU, so few should), and a request waits at most `db_pool_timeout` (3 s) for one; then it is answered 503 with `Retry-After`. A job worker's pool is made large enough for its threads. No connection may wait for somebody else's server. Code that calls one does it inside `with env.cr.outside():`, which commits, gives the connection back, and starts a new transaction afterwards (records are read again); `cr.checkpoint()` commits in between what must not be done twice. Only cursors whose owner allows it (`releasable`: requests and jobs) do so; in a savepoint and in tests nothing is committed. In the block the cursor cannot be used. The clients of outside services (AI providers, SMTP, IMAP, webhooks, OpenID Connect) call `modora.db.check_outside(service)`, which warns (`ConnectionHeld`) when the thread holds a connection. A request or job that has committed part of its work is not run again after a conflict.

**Metrics** (P20.2, `modora.metrics`). With a `metrics_token`, `GET /web/metrics` answers in the Prometheus text format, before a database is chosen: requests and their times by route and status, queries and their time, connections in use, their limit and the waiting for them, jobs by queue and state, live connections, memory per process. Each process counts in a memory-mapped file of its own in a folder that `modora run` makes, so whichever worker is asked adds up all of them, counters of workers that have ended included. Routes are labelled by their pattern and unknown ones as one, so no record, user or database shows in a label.

`dbfilter` must match the database name in full; `%h` is replaced by the requested host and `%d` by its first label (`^%d$` serves `acme.example.com` from `acme`).

**Host names** (P25.2, `modora.db.hosts`). `modora host add <host> <database>` lists a host in the table `modora_host` of the configured database: shared by all web servers of an installation, and outside every model, so no administrator of a hosted database can claim a name. It is read with the list of databases over one connection, at most every 5 s and in the background; after 30 s without requests the next one waits for it, so a name that moved never shows its old database for long. A listed host uses its database and nothing else, whatever `dbfilter`, the header, `?db=` or the cookie say. As soon as hosts choose databases (one is listed, or the filter has `%h` or `%d`), a host without a database gets a 404 for every path but the probes. The main host of a database is copied to its `web.base_url`, which all links use. `GET /web/database/host?domain=` tells a proxy whether to get a certificate for a name; names that only `%d` finds are refused there, since anybody can point `acme.<their domain>` at the server.

`proxy_mode` trusts `X-Forwarded-For/-Host/-Proto`. Routes with `auth="none"` (health check, database list) run without a database or transaction. Errors become `{"error": {"type", "message", "status"}}` (JSON routes) or plain text (HTTP routes): `AccessError` 403, `MissingError` 404, `ValidationError` 422, other `UserError` 400, integrity errors and conflicts that remain after the retries 409, unexpected errors 500 (logged; the traceback is sent only with `--dev debug`).

**Logging** (`modora.log.setup_logging`, run by the CLI and by each worker process of `modora run`): standard error, one line per record as `<time> <pid> <LEVEL> <logger> <db> uid=<user>: <message>`, the database and user taken from the thread's request. Unexpected errors log their traceback (`ERROR`), refused requests one `INFO` line with status, type and message, requests slower than `log_slow_ms` a `WARNING`; the client reports uncaught errors, unhandled rejections and render errors of signed-in users to `POST /web/client/error` (logger `modora.client`, clipped, once per message and at most 20 per page; refused RPC calls are not sent again). The HTTP client libraries stay at `WARNING` below `debug`, and finished jobs log at `DEBUG`.

**Errors in the database** (`modora.error_log`, P18.9): a handler on the logger `modora`, installed by the server and the job runner, keeps every record at `ERROR` and those of `modora.client` as `sys.error` rows of the database they are about (the request's, or that of `error_log.origin`, which the job runner sets). Nothing has to report an error twice. Equal errors (the same exception through the same functions; for texts, the same but for the numbers) are one row with a count, found by a fingerprint with a unique index. A thread of the process gathers them for half a second and writes them on a connection of its own, so a failed request does not wait and its rolled back transaction does not matter; at most 500 wait and 2,000 are kept per database, and failing to write one is only a debug line. `_gc` deletes them 30 days after they were last seen.

**Databases older than the code** (P15.5). Building a registry compares the tables and columns of the installed modules with the database's (`missing_schema`, one query) and raises `DatabaseOutdated` when some are missing. `Registries` logs it once and keeps it until the registry sequence changes, so a request costs one small query; the server answers 503 (`ServiceUnavailable`, without the details, which are in the log), job workers wait, and both go on after `modora module upgrade` without a restart. A database whose modules have a higher version than the code (`DatabaseNewer`: another server upgraded it) is refused the same way, so of several servers only those with the current code serve it. `/web/health` (the process answers) and `/web/ready` (the database can be used) are routed before a database is opened. Every response has `X-Content-Type-Options: nosniff`, and HTML without a `Content-Security-Policy` of its own gets `frame-ancestors 'self'; base-uri 'self'; object-src 'none'`.

### 3.2 Process model
| Process | Command | Role |
|---|---|---|
| HTTP workers | `modora run --workers N` | Granian worker processes, each with a thread pool for sync handlers; a worker that exits unexpectedly (e.g. killed when memory runs out) is replaced, the others keep serving. Without job threads, the process that watches them is `modora.http.supervisor`, which `modora run` turns into (same process id): it imports only Granian (on free-threaded Python the workers are threads of this process, which then has it all). A few seconds after a heavy request (256 KiB in and out, or a second) or job, freed memory is given back to the system (`modora.tools.memory`, glibc) |
| Job workers | `modora jobs --concurrency M` (or `run --job-workers M`) | Queued jobs and due crons of all databases served (§9.1) |
| Services | `modora service install` (P25.4) | Writes both down for the system: `modora.service` with a `Manager` each for systemd, launchd and Windows. What is written comes from a `Unit` without looking at the system (`--print`, tests); files without its mark are never touched. Accounts: `modora` (Linux), who runs sudo (macOS), a virtual account per service (Windows). On Windows `service/host.py`, run by the Python below the environment, is the service: it keeps Modora running and logging, and ends it with Ctrl+C; a job object ends everything with it. `tools/service_check.py` tries it for real: Linux and Windows in CI, macOS in a workflow of its own, when the service changes and every week |
| Shell | `modora shell -d …` | IPython/ptpython with `env` |

**Container image** (`Dockerfile`, `ghcr.io/bytesraw/modora`, `linux/amd64` + `linux/arm64`): a Node stage builds the web client, a build stage makes the wheel and exports `uv.lock`'s pinned requirements (with the `postgresql` extra), and the runtime stage (`python:3.14-slim`) installs both into `/opt/modora` (a venv with pip, for derived images that add addon distributions). It runs as uid 1000 with `ENTRYPOINT ["modora"]` (default command `run`), the configuration file `/etc/modora/modora.conf` (`docker/modora.conf`: listen on `0.0.0.0`, `data_dir` and a SQLite fallback in the volume `/var/lib/modora`, `addons_path` `/mnt/addons`), so `MODORA_*` variables override it, and a health check on `/web/health`. `docker/compose.yaml` runs `web` (`run -i …`, which initializes the database on the first start), `jobs` and PostgreSQL; `docker/smoke.sh` tests it in CI and before each release push. `docker/compose.cluster.yaml` (P20.5) runs two web servers behind a proxy that asks `/web/ready`, a job server, PostgreSQL and a bucket; `docker/cluster_smoke.py` stops and kills them in CI while records are saved and jobs run.

Free-threaded Python (one process, N threads) was evaluated in P9.5 (`docs/benchmarks.md`): on 3.14t single-threaded work is 20–25% slower and threads scale to 1.6× on PostgreSQL and not on SQLite, so process workers on the GIL build stay the default. The code is thread-safe: no mutable module-level state, a registry per DB (its lock is taken only to rebuild it, never on the per-request sequence check), and one env per request; CI runs the tests on 3.14t.

### 3.3 Why the ORM is synchronous
Business code reads data lazily (`order.customer_id.country_id.code`). An async ORM would need an `await` at every step, which breaks the style this framework exists for. Sync handlers run in a thread pool under ASGI. Anything slow or IO-heavy goes to jobs.

---

## 4. ORM

### 4.1 A model, end to end
```python
# addons/shop/models/order.py
from modora import api, fields, models, Command
from modora.exceptions import UserError


class ShopOrder(models.Model):
    _name = "shop.order"
    _description = "Shop Order"
    _order = "date desc, id desc"

    name = fields.Char(required=True, default="New", index=True)
    date = fields.Datetime(default=fields.Datetime.now)
    customer_id = fields.Many2one("contact.contact", required=True, ondelete="restrict")
    line_ids = fields.One2many("shop.order.line", "order_id")
    state = fields.Selection([("draft", "Draft"), ("confirmed", "Confirmed"), ("cancelled", "Cancelled")],
                             default="draft", required=True)
    amount_total = fields.Float(compute="_compute_amount_total", store=True, digits=(16, 2))

    @api.depends("line_ids.subtotal")
    def _compute_amount_total(self):
        for order in self:                       # batch: self is the whole recordset
            order.amount_total = sum(order.line_ids.mapped("subtotal"))

    @api.constrains("line_ids")
    def _check_lines(self):
        for order in self.filtered(lambda o: o.state == "confirmed" and not o.line_ids):
            raise UserError(f"Order {order.name} has no lines.")

    def action_confirm(self):
        self.write({"state": "confirmed"})
        return True


class ShopOrderLine(models.Model):
    _name = "shop.order.line"
    _description = "Shop Order Line"

    order_id = fields.Many2one("shop.order", required=True, ondelete="cascade", index=True)
    product = fields.Char(required=True)
    quantity = fields.Float(default=1.0)
    price = fields.Float()
    subtotal = fields.Float(compute="_compute_subtotal", store=True)

    @api.depends("quantity", "price")
    def _compute_subtotal(self):
        for line in self:
            line.subtotal = line.quantity * line.price
```
```python
>>> order = env["shop.order"].create({
...     "customer_id": env.ref("contact.demo_alice").id,
...     "line_ids": [Command.create({"product": "Pen", "quantity": 3, "price": 2.5})],
... })
>>> order.amount_total
7.5
>>> env["shop.order"].search([("state", "=", "draft"), ("amount_total", ">", 5)]).action_confirm()
```

### 4.2 Model kinds
| Class | Table | Use |
|---|---|---|
| `models.Model` | yes | Persistent business objects |
| `models.TransientModel` | yes, rows auto-vacuumed | Wizards and dialogs |
| `models.AbstractModel` | no | Mixins and shared behaviour |
| `models.QueryModel` | no, the rows of a `SELECT` | Read-only reports over other models (§5.8) |

### 4.3 Inheritance
```python
# 1) Extend in place, from another module: adds fields and overrides methods
class ShopOrderDiscount(models.Model):
    _inherit = "shop.order"
    discount = fields.Float()

    def action_confirm(self):
        self._check_discount_policy()
        return super().action_confirm()          # chain through every installed extension

# 2) New model from mixins
class Ticket(models.Model):
    _name = "help.ticket"
    _inherit = ["mixin.timestamps", "mixin.archivable"]

# 3) Delegation: a record "is" another record (fields are proxied)
class Employee(models.Model):
    _name = "hr.employee"
    _inherits = {"contact.contact": "contact_id"}
    contact_id = fields.Many2one("contact.contact", required=True, ondelete="cascade")
```

### 4.4 Registry and class composition
Each database has its own `Registry`. Classes in addon code are **definitions**. When a registry loads, the concrete class for each model is assembled from the definitions of the modules **installed in that database**, in dependency order. That is what makes `_inherit` + `super()` work across modules, and lets two databases on one server have different modules installed.

```mermaid
flowchart TB
    subgraph code["Python definitions (all installed packages)"]
        A["shop: shop.order"]
        B["shop_discount: _inherit shop.order"]
        C["shop_loyalty: _inherit shop.order"]
    end
    subgraph db1["Registry for db 'acme' (shop, shop_discount, shop_loyalty)"]
        P1["shop.order = type(.., (loyalty_def, discount_def, shop_def, BaseModel))"]
    end
    subgraph db2["Registry for db 'demo' (shop only)"]
        P2["shop.order = type(.., (shop_def, BaseModel))"]
    end
    A --> P1
    B --> P1
    C --> P1
    A --> P2
```

### 4.5 Environment, recordsets, cache, prefetch
- `env = Environment(cr, uid, context, su=False)`. `env[model]`, `env.ref(external_id)`, `env.user`, `env.company`, `env.lang`.
- Variants: `records.sudo()`, `.with_user(u)`, `.with_context(k=v)`, `.with_company(c)`.
- A **recordset** is an immutable ordered tuple of ids bound to an env. It supports iteration, `len`, `|` `&` `-`, `filtered`, `mapped`, `sorted`, `grouped`, `ensure_one`, `exists`.
- **Transaction-level cache:** one cache per transaction, keyed by (field, record id).
- **Prefetch:** reading `rec.customer_id.name` inside a loop loads that field for the *whole* prefetch set in one query, which avoids N+1. Reading a one2many of a few records (up to 100: a form, a page) loads the children with their prefetchable columns in the same query, since they are nearly always read next (who created and changed them, and when, only when asked for); for more records (batch computations, whose children are usually cached already) only the children's ids are read.
- **Drafts:** `model.new(values, origin=record)` is what `onchange` computes a form with. A computed field that is not stored and declares no `@api.depends` (a count of related records) has the origin's value there, since nothing in the form changes it; in a domain, a record that does not exist yet matches nothing.
- **Text searches are planned with their text.** On PostgreSQL a statement with `ILIKE` is never a prepared one: the plan it would get after a few runs does not know the text and may read the whole table.
- **Write buffering:** writes are kept in the cache and flushed in batches before searches, commits, or explicit `flush()`.

Performance rules from §12: access checks run once per recordset, not per field read; records that a query found under the user's read rule need no other check until the transaction writes something; cached values are already in record format; there are bulk paths (`mapped`, `read`, `sum("field")` pushed to SQL).

### 4.6 Fields and column mapping
| Field | Python | PostgreSQL | SQLite |
|---|---|---|---|
| `Char(size=None)` | `str` | `varchar` | `TEXT` |
| `Text`, `Html` | `str` | `text` | `TEXT` |
| `Integer` | `int` | `int4` | `INTEGER` |
| `Float()` | `float` | `float8` | `REAL` |
| `Float(digits=…)`, `Monetary` | `float` | `numeric` | `NUMERIC` |
| `Boolean` | `bool` | `bool` | `INTEGER` |
| `Date` / `Datetime` (UTC) | `date` / `datetime` | `date` / `timestamp` | ISO `TEXT` |
| `Selection` | `str` | `varchar` | `TEXT` |
| `Json`, `translate=True` (§9.4), `per_company=True` | `dict` / `str` / scalar | `jsonb` | JSON `TEXT` |
| `Many2one` | recordset | `int4` + FK (`ondelete`) | `INTEGER` + FK |
| `One2many` | recordset | (inverse FK) | (inverse FK) |
| `Many2many` | recordset | relation table `<a>_<b>_rel` | same |
| `Binary` | `bytes` | `bytea` | `BLOB` |
| `Binary(attachment=True)` | `bytes` | `sys.attachment` + file store (no column) | same |

**Time zones.** A `Datetime` is stored, computed with and sent over the APIs in UTC; only what people read is converted. The client shows and takes times in the zone of the browser, filters by day included. What the server writes for a person (PDFs, emails, quiet hours, new meetings) goes by `auth.user.tz`, which is `context["tz"]`: the client saves the zone of the browser there when the user has none (`tz_known` in the session info), and one chosen in the profile stays. A `Date` is a day without a zone. What is about days goes by `env.zone`, the zone of `context["tz"]`, else UTC: `fields.Date.today(self)` and date defaults, the periods of `read_group` (`local_time` in `modora.db.functions`: `timezone()` on PostgreSQL, a function of the connection on SQLite), a datetime compared with a day in a domain (the moment that day begins, so the domain of a group finds what it counted), the dates in the numbers of `sys.sequence`, and the times in imported and exported files. `fields.Date.today()` without records is the UTC day. Scheduled actions that are about people ask for the day of each (`user._today()`: activities due, digests); a stored day must not depend on who computes it: a won deal counts on the day of its owner. The budgets of the assistant count UTC days.

**Exact amounts** (P27.1, `modora.tools.amounts`, in SQL `modora.db.amounts`, in the client `@modora/core`). What is multiplied, split or taxed is counted in *units*, whole numbers of the currency's smallest step, and kept as fractions of whole numbers in between; no result depends on a float. One rule makes parts add up: **what belongs together is rounded together** (`share`). The sum of the exact parts is rounded half away from zero, each part is rounded down, and the units still missing go to the parts that lost most (then to the larger, then to the first; in a refund the other way round, so it takes back what was charged). `split` divides an amount by weights, `compute_taxes` a tax over lines (§5.9). The three implementations answer the same: 100,000 documents drawn from the same random numbers give the same digest in `packages/modora/tests/tools/amount_vectors.json`. An app never writes its own rounding.

Common parameters: `string`, `help`, `required`, `readonly`, `index`, `default`, `copy`, `groups`, `compute`, `store`, `inverse`, `search`, `related`, `depends`, `precompute`, `translate`, `per_company`.

**Amounts.** A `Monetary` value is rounded to the currency its `currency_field` names (default `currency_id`): on `create`, `write` and drafts, on every assignment of a compute method (which so reads back what is stored), and, for entered amounts, when the record's currency is written. `Registry.amounts` lists the fields per currency field; `BaseModel._round_amounts` groups the values of a batch by currency and the currency model rounds them (`_round_amounts(values)`, half away from zero, in decimal; when the currency is in the cache already, dictionary lookups and one float operation do: `Transaction.rounded`). `digits=` replaces the currency's precision, related amounts are rounded at their source, and without a currency nothing is rounded.

**Multi-company fields.** `per_company=True` (stored, not computed, not required, not indexed; scalar or Many2one) keeps one value per company in a JSON column, `{"<company id>": value}`, read with the row in the same query. Records read and write the value of `env.company` (writing an empty value removes that company's value); domains, `ORDER BY` and `read_group` extract it (`col->>'<id>'`, typed). A per-company Many2one has no foreign key, so a deleted target is not cleared. Making an existing field per-company moves its values under the main company (lowest id) at schema sync. `Many2one(same_company=True)` is a constraint run by `create` and `write` in batch: the linked record's `company_id` must be empty or the record's `company_id` (on a per-company field, `env.company`), else `ValidationError`. A browser session chooses its companies with `POST /web/session/companies` (kept in `sys.session.context`, dropped when the user loses one of them); the client's top-bar switcher sets the current company and the ones shown too, and sends them as `allowed_company_ids`.

**Guards** (P31). `models.Constraint` is about one row as it is. A `models.Guard` is about a change, and may look at other rows: on the operations it names (`insert`, `update`, `delete`), the database refuses a row for which its condition holds.
```python
_final = models.Guard(
    "update delete", "OLD.state = 'posted'", "A posted entry does not change.",
)
```
It is a trigger named `<table>_<attribute>_guard` on both databases, so it also stops SQL written around the ORM. The condition is SQL both understand, over `OLD` and `NEW` (`IS DISTINCT FROM` compares with empty values, `{changed:a,b}` is short for "one of these columns changes"), and the message reaches people like that of a constraint. A guard is made again when its text changes, and stands down while `sync_schema` alters tables and while an archive is loaded. On PostgreSQL a table with a guard against deletion cannot be truncated either. Guards are for what must hold whoever writes; a rule people meet every day is checked in Python first, where the message can name the record.

**Custom fields** (P11.10, P26). A model with `_custom_fields = True` gets a `custom` JSON column (`jsonb` / JSON `TEXT`); `sys.custom_field` rows define typed fields named `custom_<slug>` on it (kinds, formulas and rules: §6.7). Each becomes a `Field` with `custom=True`. Those whose value is a key of the column (`keyed=True`) have no column of their own: they are computed from `custom` and written back into it (one `UPDATE` per batch), and domains, `ORDER BY`, `read_group`, `fields_get`, import and export treat them like stored fields through the typed SQL expression `custom->>'<name>'` (`modora.orm.custom_fields.sql_value`). *Indexed* fields get an expression index of that same expression on PostgreSQL (`<table>__<name>_cindex`). Adding, changing or removing one needs no DDL on the table and no registry rebuild: `modora.orm.custom_fields.install()` patches the classes' `_fields` and the registry's maps in place (copy and swap under the registry lock, from the maps without custom fields; fields that did not change stay the same objects) and drops the cached views; other processes follow a stamp (`sys_registry_signal` row 5, bumped at commit) checked at request start, job start and loader builds. Removing a field strips its key from every row in one statement. Views show the fields where they place `ui.custom_fields()` (form: fields; list: optional columns, amounts added up; search: fields for text, selection and links plus a group-by each); `base` lists them in Settings › Technical › Custom fields.

**Search index** (P13.8). `_search_fields = ("name", "email", …)` names the stored text columns a record is found by, by any part of them. The database keeps the index, so it follows every flush and also SQL writes: on PostgreSQL a GIN index with `pg_trgm` over the columns joined with spaces, on SQLite an FTS5 table (`trigram` tokenizer) filled by triggers. `sync_schema` creates it, changes it with the declaration and drops it. The `Matches(words)` domain node compiles to it, so record rules and the active filter apply as in any search; words shorter than three letters only narrow. On PostgreSQL the index also serves every `like` and `ilike` filter on one of these fields (`name_search`, a relation searched by name, a custom filter): the condition on the joined text is added to the one on the column, which it follows from, so the result is the same. Without the right to create the extension, the same search reads the table. `sys.search.find` asks for 100 matches without an order and ranks those: names and values that start with the first word first.

Fields are typed generics (`fields.Char` is a `Field[str]`), so IDEs autocomplete `rec.name: str`.

**Empty values.** Missing values read as `None` for text, dates, selections and JSON, `0` / `0.0` for numbers, `False` for booleans and an empty recordset for relations. Writing `False` or `None` clears a field (except `Json`, where `False` is a value). An empty `Json` field is `NULL`, never the JSON value `null`, so a domain finds it with `= None` (or `= False`) like any other empty field. Numbers and booleans default to `0` / `False` on create, so they are rarely `NULL` in the database.

### 4.7 Domains → SQLAlchemy Core
```python
domain = ["|", ("state", "=", "draft"), "&", ("amount_total", ">", 100), ("customer_id.country_id.code", "=", "SA")]
# Domain AST → normalized → SQLAlchemy Core:
#   SELECT shop_order.id FROM shop_order
#   LEFT JOIN contact_contact c1 ON c1.id = shop_order.customer_id
#   LEFT JOIN locale_country c2 ON c2.id = c1.country_id
#   WHERE shop_order.state = :p1 OR (shop_order.amount_total > :p2 AND c2.code = :p3)
#   ORDER BY shop_order.date DESC, shop_order.id DESC
```
Operators: `= != > >= < <= in not in like ilike =like =ilike child_of parent_of any not any`, plus dotted paths.

Domains coming from clients are **data** (JSON lists), never evaluated as code. Because SQLAlchemy dialects handle the PG and SQLite differences (`ilike`, JSON access, `FOR UPDATE SKIP LOCKED`, upsert), the ORM never branches on the database type.

### 4.8 Raw SQL escape hatch
```python
from modora.tools import sql
rows = self.env.cr.execute(
    sql("SELECT customer_id, sum(amount_total) FROM shop_order WHERE state = :s GROUP BY 1", s="confirmed")
).fetchall()
self.env["shop.order"].invalidate_model(["amount_total"])  # keep the cache coherent after raw writes
```
Named binds work on both databases, and list values expand for `IN :ids`. Use `self.env.cr.dialect` when SQL genuinely differs. Writes are buffered, so call `self.env.flush_all()` (or `model.flush_model([...])`) before raw SQL that reads ORM-written data. `cr.execute()` refuses plain strings: every statement is a SQLAlchemy construct or `sql()` text with binds.

### 4.9 Access control
A single model, **`sys.access`**, holds both model-level permissions and record-level rules:
```csv
# addons/shop/security/sys.access.csv  (CSV data files are named after their model, §7)
id,name,model,group_id,operations,domain
shop_order_user,Own orders,shop.order,base.group_user,crud,"[('create_uid', '=', user.id)]"
shop_order_manager,All orders,shop.order,group_manager,crud,
```
`operations` uses the letters `c`reate, `r`ead, `u`pdate (write) and `d`elete (unlink). A row without `group` applies to every user. For a user and an operation:

- the operation is allowed when at least one active row grants it to the user; a model without any row is closed to everyone but the superuser;
- the allowed records are the **union** of the granting rows' domains (a row without domain allows all records).

A user's groups include the groups they imply (`auth.group.implied_ids`, e.g. `base.group_admin` implies `base.group_user`). Domains are stored as text and evaluated by a small safe interpreter (`modora.tools.expr`: literals, lists, `user`, `uid`, `company_ids`, attribute access; never `eval`). The ORM enforces the rules in `search` (and everything built on it), in reads (once per record and user, in batches, including values already in the shared cache), and in `write`/`unlink`/`create` (one query per call). Use `sudo()` to bypass them in trusted server code. Field-level `groups="base.group_manager"` (external ids) hides fields from `read`/`write`/`create` for non-members, and `private=True` hides a field from everyone but superuser code (secrets: password hashes, token hashes); neither kind of field can be used in a search domain, an order, a grouping, an aggregate or an export by those users (dotted paths and `any` included), so searches cannot leak their values. Attachments follow their record: an attachment with `res_model`/`res_id` is reached only by users who may read that record (its rule is ANDed with a subquery of the record's own rule), unless it is `public`. The public API is the security boundary (Ora acts with the user's API rights, §9.8): public methods that elevate with `sudo()` check the caller first, a test lists each with the reason it is safe, and `access_matrix.txt` snapshots every model × group (operations, rules, hidden fields) so access changes show in review. Private fields are left out of default reads, `fields_get`, the OpenAPI document and the prefetch (a record's other fields are read without them, so a secret is fetched only by the code that asks for it). A registry without `sys.access` (a bare test registry) does not check access.

### 4.10 Conventions
| Item | Convention |
|---|---|
| Model name | `<app>.<entity>` in lowercase with dots (`shop.order.line`) |
| Table name | the model name with `.` → `_` (`shop_order_line`), overridable with `_table` in the model's own definitions (a mixin's table name is never inherited) |
| Magic columns | `id`, `create_uid`, `create_date`, `write_uid`, `write_date` |
| External ID | `<module>.<name>`, stored in `sys.external_id` |
| Framework models | the `sys.*` namespace (§5.4) |
| Index / constraint names | `<table>__<field>_index` for `index=True`, `<table>_<attribute>` for `models.Index`/`UniqueIndex`/`Constraint` |

### 4.11 Database support
| | PostgreSQL ≥ 14 | SQLite ≥ 3.45 |
|---|---|---|
| ORM, all first-party addons | ✅ | ✅ |
| Concurrency | MVCC, many writers | WAL, single writer, `busy_timeout` |
| Job queue / bus | `SKIP LOCKED` + `LISTEN/NOTIFY` | `BEGIN IMMEDIATE` (jobs) + polling |
| Intended for | production | development, tests, embedded and small installs |
| Later | MySQL/MariaDB, MSSQL through SQLAlchemy dialects | |

### 4.12 Semantics fixed by the implementation
| Topic | Rule |
|---|---|
| Recordset equality | `a == b` compares the model and the **set** of ids (order is ignored); `<=`, `<` are subset tests; recordsets are hashable. `a._ids` keeps the order. |
| x2many commands | Tuples with a string operation: `("create", 0, vals)`, `("update", id, vals)`, `("delete", id)`, `("unlink", id)`, `("link", id)`, `("clear",)`, `("set", 0, ids)`, built with `Command.*`. JSON lists of the same shape are accepted; a plain list of ids or a recordset means `set`. One2many `unlink` deletes the child when the inverse is required, else clears it. |
| `create` | Always batch: overrides receive a **list** of dicts (the registry normalises a single dict). One multi-row `INSERT … RETURNING` per page of 1000 rows; One2many `create` commands of all records go into one `create` on the comodel. |
| Computed fields | Stored computes run lazily (on read, `search` or flush) for all pending records at once, as superuser. Explicit values given to `create`/`write` win over the computation. `precompute=True` computes before the `INSERT` (no follow-up `UPDATE`). Non-stored computes are cached per transaction and invalidated through the dependency tree. |
| Related fields | Read-only unless declared `readonly=False` (then writes go to the target record); searchable through the path; `store=True` makes them stored computes. |
| `_write_each(vals_list)` | For methods that work out different values for many records (prices of lines, names of variants): one round of access checks, dependents and constraints, and one batched `UPDATE`. It does not call the models' `write` methods. |
| `_inherits` | The child gets related proxies of the parent's fields; `create` creates the parent first (one batched call); `copy` creates a new parent. |
| In-memory records | `new()` ids are falsy `NewId` objects; changes on them never reach real records' caches or the database. `onchange()` diffs what the client sent with the result of applying the change and running `@api.onchange` methods; One2many rows that do not exist yet are answered as their values, so a default can put rows in a new form. Commands for a One2many of a saved record apply to the lines it has, so a client sends only the lines it touched. Read-only fields are always answered: the client does not send them, and what it shows may come from a change taken back. A line edited in the form of a record that is not saved gives that record as `parent`, `{"field": <its Many2one>, "id": …, "values": <unsaved changes>}` (with a `parent` of its own for a line of a line), and sees it in memory. |
| Schema sync | Idempotent. New columns of required fields and of booleans are filled with the field's constant default (an empty boolean reads as no). PostgreSQL alters in place; SQLite rebuilds a table (copy, swap, foreign keys checked) when nullability, foreign keys or checks change. |
| Query contracts | `modora.tests.assert_query_count` counts statements as the driver executes them (a batched insert counts one per page). |
| `read()` fetching | Only values the cache lacks are fetched (`search_read` reads its rows once), and the stored columns a non-stored compute depends on come with the other columns (`read(["display_name"])` fetches `name` in the same query). |
| Typing | `BaseModel` declares a type-checking-only `__getattr__`, because fields and methods from other modules are composed at runtime. `super()` calls between extensions are dynamic too: addon modules may need `# pyright: reportAttributeAccessIssue=false`. |

---

## 5. Module system

### 5.1 Packaging
**First-party addons are built in.** Every addon maintained in this repository (`base`, `web`, `locale`, `contact`, `mail`, …) lives in `packages/modora/src/modora/addons/` and ships in the `modora` wheel, so a Modora release is one version of the framework and all of its addons, and nothing else has to be installed:
```bash
pip install modora                    # or: uv add modora
modora run -d acme -i locale          # install the built-in `locale` module into database `acme`
```
Their Python dependencies are dependencies of `modora` itself. Installing the package only makes the addons *available*: each database installs the modules it uses (`modora module install`, `modora run -i`), and an addon that no database installs does nothing.

Anything else (customizations, third-party apps, the `shop` reference apps of P8) is its own Python distribution that depends on `modora` and adds addons through the same **entry points**. They should be named `modora-<vendor>-<name>`, since a `modora-` name on PyPI does not by itself mean an official package:
```toml
# addons/shop/pyproject.toml
[project]
name = "modora-shop"
version = "0.1.0"
license = "Apache-2.0"
dependencies = ["modora>=0.1", "modora-contact"]

[project.entry-points."modora.addons"]
shop = "modora.addons.shop"

# the project folder is the addon folder; the wheel puts it in modora/addons/shop/
[tool.hatch.build.targets.wheel]
include = ["**"]
exclude = ["/pyproject.toml", "/README.md"]
dev-mode-dirs = [".."]                # editable installs: see below

[tool.hatch.build.targets.wheel.sources]
"" = "modora/addons/shop/"
```
```
site-packages/modora/
├── orm/ http/ cli/ tools/ …
└── addons/
    ├── __init__.py      # __path__ also includes --addons-path folders (dev mode)
    ├── base/            # built in: shipped in the `modora` wheel
    ├── locale/          # built in
    ├── web/             # built in (+ prebuilt React bundle)
    └── shop/            # contributed by the `modora-shop` wheel
```
Discovery = entry points ∪ `--addons-path` folders, so a module can be used from source during development or installed from its own package (`uv add modora-acme-library`). The addons of the tests, in `tests/addons/` (`shop`, `shop_discount`, `widget_example`), are packaged the same way, so the tests cover it; they are not published, and the examples of this document are taken from them. No source checkout is needed for production installs. An `--addons-path` folder holds addon folders directly and takes precedence over an installed addon of the same name: such folders are put first in `modora.addons.__path__`, and the folders holding addons of editable installs are appended. A distribution's project folder is the addon folder itself, as for built-in addons (§5.3); hatchling installs such a prefixed path in editable mode only when `dev-mode-dirs` names the folder to put on `sys.path` (`..`, the folder holding the addon), and discovery reads the project folder from the install's `direct_url.json` (PEP 610) and adds its parent (`addons/`) to the package path. A distribution laid out as `modora/addons/<name>/` inside its project folder works too: `modora/addons` folders found on `sys.path` are appended as well. The `modora` distribution declares its built-in addons (`base`, `locale`, …) the same way.

One process runs one version of each addon's code, so all the databases it serves use that version; each database records the version it was installed or upgraded at in `sys.module` and catches up with `modora module upgrade`. Databases that must stay on different code versions are served by separate environments (one virtualenv or image per version, routed by `dbfilter` or a reverse proxy). A module's model definitions are the model classes bound at module level in its package, in the order they were created.

### 5.2 Manifest
```python
# addons/shop/__manifest__.py
{
    "name": "Shop",
    "version": "0.1.0",
    "summary": "Orders and order lines",
    "depends": ["contact"],
    "data": ["security/groups.py", "security/sys.access.csv", "data/sequences.py"],
    "demo": ["demo/orders.py"],
    "license": "Apache-2.0",
    "application": True,
    "auto_install": False,
    "modora": ">=0.2",                 # the Modora versions it works with
    "post_init": "setup_defaults",     # a function of the addon package, called with env
}
```
The file is read with `ast.literal_eval`, never executed. Keys: `name` (required), `version` (numbers, `1.2.0`), `summary`, `description`, `author`, `website`, `category`, `license`, `depends`, `data`, `demo` (`.py`/`.csv` paths inside the addon), `application`, `auto_install` (`True`: when all `depends` are installed; a list: when those modules are), `connects` (a sentence: the module joins the apps it depends on and is switched on and off in Settings, §5.11; with it the hook `switched_on`), `installable`, `modora` (conditions on Modora's version, `>=0.2,<0.4`: installing and upgrading refuse the module otherwise, a running server warns; a manifest for another version may have keys this one does not know), and the hooks `pre_init` (before the schema sync), `post_init` (after the module's data) and `uninstall` (before its data and tables go), each naming a function of the addon package that receives `env`. Unknown keys and wrong types are errors that name the file.

### 5.3 Addon layout
A built-in addon is the `modora/addons/<name>/` folder under `packages/modora/src/`, with its tests in `packages/modora/tests/addons/<name>/`. A separately packaged addon has the same layout, with its `pyproject.toml` (and `README.md`) next to the manifest; the wheel maps the folder to `modora/addons/<name>/` (§5.1):
```
addons/shop/
├── pyproject.toml           # not shipped in the wheel
├── __init__.py              # from . import models, controllers
├── __manifest__.py
├── models/                  # one file per model (or per small group of models): fields, methods,
│                            #   @view methods and @report methods, in the model's own class
├── data/  demo/             # Python records + CSV: actions and menus, sequences, templates
├── security/                # groups.py, sys.access.csv
├── controllers/             # @route controllers
├── static/dist/             # optional prebuilt React widgets (a wheel `artifacts` entry)
├── i18n/                    # .po files
├── migrations/              # <version>/pre_*.py · post_*.py · end_*.py
└── tests/
```
**Everything that belongs to one model is defined in that model's class**: its fields, computes, constraints and actions, its views (`@view`, §6.2) and its printed documents (`@report`, §9.2). Renaming a field then touches one file, and each model has one definition per module. A module that extends another module's model does it the same way, in one `_inherit` class holding its fields, methods and view extensions (§6.3). What belongs to the app or to several models stays in data files: actions and menus (one model may have several actions, and an app may open another module's model), groups, access rules, sequences and templates. A file that grows too long is split by model, not by kind.

Tests that need several of the addons in `tests/addons/` together (the M3 flow, installing and uninstalling `shop_discount`) are in `tests/`, outside every addon, since `modora test` imports each `test*` module of an addon's `tests` package.

### 5.4 Core addons and framework models
All of these are built in (§5.1).

| Addon | Models |
|---|---|
| `base` | `sys.model`, `sys.model.field`, `sys.module`, `sys.module.dependency`, `sys.external_id`, `sys.access`, `sys.config`, `sys.sequence`, `sys.attachment`, `sys.menu`, `sys.action`, `sys.lang`, `sys.session`, `sys.api_key`, `auth.user`, `auth.group`, `auth.token`, `auth.throttle`, `auth.passkey`, `auth.oidc_provider`, `auth.oidc_identity`, `org.company`, `org.team`, `org.team.member`, `org.schedule` (+ hours, holidays), `sys.view`, `sys.bus`, `sys.job`, `sys.cron`, `sys.audit`, `sys.settings`, `sys.saved_search`, `sys.field_default`, `sys.user_setting`, `sys.custom_field`, `sys.event`, `sys.webhook` (+ deliveries, inbound), `sys.automation_rule` (+ actions, runs). Controllers: health, database list, sessions (login with throttling and a second step, logout, session info, company choice), accounts (reset and invitation links, passkeys, OpenID Connect), `/rpc`, `/api/v1`, file content and uploads (§8), inbound webhooks (`/web/hooks/<token>`) |
| `web` | The React client bundle and its routes (§10). The client RPC methods (`fields_get`, `get_views`, `read_spec`, `search_read_spec`, `save`, `name_search`, `read_group_spec`) are methods of every model (`modora.orm.client`), because an addon cannot extend all models; `onchange` and `read_group` are core ORM methods |
| `locale` | `locale.country`, `locale.country.state`, `locale.currency`, `locale.currency.rate` |
| `contact` | `contact.contact` (companies and people: address, channels, tags, image, industry, tax id; a person's display name includes their company; companies form a hierarchy through `parent_id`), `contact.tag`, `contact.address.mixin` (address fields and the `_address_problems` validation hook), `contact.address` (delivery, billing, other), `contact.industry`, `contact.bank_account` (IBAN check), `contact.merge` (wizard); the Contacts app (kanban, list, form, search views, demo data) |
| `mail` | `mail.message`, `mail.message.change`, `mail.follower`, `mail.activity`, `mail.activity.kind`, `mail.cadence` (+ steps), `mail.inbox`, `mail.route`, `mail.template`, the `mail.thread` mixin and the form `chatter` (§9.3) |
| `attribution`, `crm` | §5.8 |
| `catalog` | §5.9 |
| `sales`, `crm_sales` | §5.10, §5.11 |
| `approvals`, `purchasing` | §5.12, §5.13 |
| `accounting` | §5.14 |
| `agenda` | `agenda.event`, `agenda.attendee`, `agenda.series`, `agenda.feed`, `agenda.feed.link` (wizard): events of any record, invitations by email, repeated events and calendar feeds (§9.3.1) |
| `discuss` | `discuss.room`, `discuss.member`, `discuss.message`, `discuss.reaction`, `discuss.reference`: team chat (§9.9); `discuss.call`, `discuss.call.person`: calls (§9.10) |
| `discuss_agenda` | no models of its own: meetings held as calls (§9.10); installed by itself when `discuss` and `agenda` both are |
| `discuss_ai` | no models of its own: `@Ora` in rooms and the `read_room` tool; installed by itself when `discuss` and `ai` both are |

### 5.5 Install / upgrade pipeline
```
modora module install shop -d acme
 1. resolve the dependency graph (manifest depends, by depth then name) + auto_install modules
 2. import packages, compose a new Registry with the new module set
 3. pre_init hooks of new modules (pre-migrations of upgraded ones)
 4. schema sync (SQLAlchemy Inspector + DDL): tables, columns, m2m tables, FKs, indexes, constraints;
    then drop the tables/columns that sys.model(.field) records but the registry no longer has
 5. reflect the registry in sys.model / sys.model.field; refresh the sys.module catalogue
 6. per module, in order: data files (Python records · CSV · noupdate handling) + demo files,
    then the post_init hook (post-migrations); the module is marked installed
 7. views: each module's @view methods run before its data files (step 6) and are stored as
    sys.view records; every primary view of the models they touch is then combined and validated
 8. end-migrations, then bump the registry sequence (other workers reload)
```
Every operation runs in one transaction (on SQLite, a table rebuild commits early). Upgrade runs `migrations/<version>/pre_*.py`, then steps 2–7, then `post_*.py` and `end_*.py`, for the versions above the installed one up to the manifest's, oldest first. Each script defines `migrate(env, version)` (`version` is the one installed before; `pre_*` scripts run before the schema sync, so they should use `env.cr` and SQL). Upgrades also install dependencies a new version added, and drop the columns and tables of fields and models it removed. Uninstall also removes every installed module depending on the ones named: it runs `uninstall` hooks, deletes the records their data files created (records of tables about to be dropped go with the table), drops their tables, columns and relation tables, and deletes their external ids.

`Loader.plan_upgrade` (`modora module upgrade --dry-run`) answers what an upgrade would do from reads only: versions, scripts, `missing_schema`, and the tables and columns to drop with the rows and values they hold. For what only changed its name, `pre_*` scripts call `rename_field(env, model, old, new)` and `rename_model(env, old, new)` (`modora.modules.migrations`): they rename the column or table, the relation tables whose names follow from it, and the rows naming the model or field, before step 4 compares; the schema sync then makes the indexes and checks again under their new names.

`sys.model` and `sys.model.field` record each model's table and owning module, and each field's owning module (the first definition that brought it to the model), column and relation table; the loader uses them to know what to drop. The registry sequence lives in the `sys_registry_signal` table: `modora.modules.Registries` keeps one registry per database and process, checks the sequence (one query) on each `get`, and rebuilds the registry when another process changed the modules.

---

### 5.6 The `base` and `locale` addons
`base` installs with every database (`modora db init`). Its data:

| Data | Records |
|---|---|
| Groups | `base.group_user` (internal users), `base.group_admin` (implies `group_user`), `base.group_public` |
| Users | `base.user_root` (id 1, inactive: the superuser that owns installation data), `base.user_admin` (login `admin`, password set by `modora db init`), `base.user_public` (inactive, in `group_public`: anonymous visitors of `auth="public"` routes act as this user); demo: `base.user_demo` (password `demo`) |
| Company | `base.main_company`; users have a default `company_id` and allowed `company_ids`, and `env.company` is the first of the context's `allowed_company_ids`, else the user's company. Whoever creates a company may work in it, the company's form lists its users, and nobody loses their default company. Open pages of users whose companies changed are told (`session/companies` on `user:<id>`). What a transaction keeps of access checks is kept per user, audience and chosen companies (`Environment.reach`) |
| Languages | ~50 `sys.lang` rows (`base.lang_<code>`) with date and number formats; only `en_US` is active |
| Parameters | `database.uuid`, `database.create_date` in `sys.config` |
| Access | `security/sys.access.csv`: users read users, groups, models, sequences, menus and actions, manage their own attachments and API keys and read or end their own sessions; administrators manage everything |

Records users are expected to edit (the company, the admin user, active languages, parameters) come from `NOUPDATE` files, so upgrades keep their changes. `base` also defines the views of users, groups, companies, modules and parameters, and the Settings app (menus for administrators); `locale` adds countries and currencies to it and extends the company form with the company's country and currency.

Framework services in `base`:

- **`sys.config`**: `get_param(key, default)` / `set_param(key, value)` (`None` removes), run as superuser and not callable remotely.
- **`sys.sequence`**: `next_by_code(code)` returns the next reference of the active sequence with that code, preferring one of `env.company` over a shared one. The number is taken with one `UPDATE … RETURNING`, so concurrent transactions wait for each other and a rolled-back transaction gives its number back (no gaps). `prefix`/`suffix` placeholders: `{year} {y} {month} {day} {doy} {week} {weekday} {hour} {minute} {second}`, for the context's `sequence_date` (default: now, in the user's time zone).
- **Passwords**: `auth.user` `create`/`write` accept `password`, hashed with Argon2id into the private field `password_hash` (never returned); setting one ends the user's other sessions. `_authenticate(login, password)` checks it in constant time whether or not the login exists and replaces outdated hashes; `change_password(old, new)` is callable over RPC.
- **`sys.session`** and **`sys.api_key`**: random 256-bit tokens (`modora_session` cookie, `Authorization: Bearer modora_…`) of which only the SHA-256 is stored, in private fields. Sessions last 7 days after their last use (the expiry moves at most once an hour); expired ones are deleted by `_gc()`. The CSRF token is derived from the session token, so nothing extra is stored. API keys may expire and be deactivated; `generate(name)` (RPC) creates one for the current user and returns it once.
- **`sys.attachment`**: `content` reads and writes the bytes; they go to the **file store**, `<ab>/<sha256>` (content-addressed, so identical files are stored once) under `<data_dir>/filestore/<database>/` or, with `file_store = s3://<bucket>/<prefix>`, in a bucket of an S3-compatible service (`modora.tools.bucket`: requests signed with Signature Version 4 on `httpx2`, no SDK); with neither, to the `db_content` column. `registry.storage` gives the store. Both kinds have the same names, so `modora filestore copy` moves a store and goes on where it was stopped. Files are never deleted with their attachment (the transaction may roll back, the content may be shared); `sys.attachment._gc_file_store()` removes unreferenced files older than a grace period. `Binary(attachment=True)` fields keep each value in an attachment with `res_model`/`res_id`/`res_field`; it is copied with the record and deleted with it.

- **Backups** (P25.5, `modora.backup`): archives of `db dump` in `backup_to`, a folder or bucket set for the server only (who may choose it could send all data away), one folder per database. A folder gets a file under its name only when it is complete and synced; a bucket gets large files in parts. The schedule is of each database (`sys.config` `backup.*`: interval, hour in a time zone, how many); `sys.backup` keeps what became of each, and its hourly cron says when it is needed (`@api.needed`). The work runs outside the transaction. Only scheduled backups are removed, so making some by hand never pushes out others. A failure is logged (so it is in `sys.error`), tried again an hour later, and told to administrators once a day through `_tell`, which `mail` extends (inbox kind `warning`, emailed whatever the user chose). `verify` loads an archive into a database named `modora_scratch_…`, which no listing of databases returns, so no server or worker opens it, and compares the rows it reads back, over the columns both have, with those of the archive.
- **Settings** (P11.8): `sys.settings` is a transient model that addons extend; its fields declare what they set with `config_param=` (a `sys.config` parameter in text form; secrets are never read back), `implies_group=` (Boolean: `base.group_user` implies the group) or `installs_module=` (Boolean: installed after the commit through `registry.loader`, the `Loader` that built the registry; clearing it uninstalls nothing). `default_get` reads the current state in one query per kind; `execute()` applies it (administrators) and returns a URL action with `target="self"` that reloads the client when modules were installed. The view `base.settings_form` (`ui.form(settings=True)`) gets one titled group per app inside its sheet; the client opens it as a fresh record each time, lists the sections and calls `execute` after saving.
- **Saved searches and defaults** (P11.9): `sys.saved_search` holds favourites of an action (domain, group-by, context; `kind="export"` rows hold `field_names` for the export dialog), personal or shared (`user_id` empty, created by administrators), with one default per user (or shared) and action; `get_saved(model, action_id, kind)` returns what the user sees, marking the default that applies (personal over shared). `sys.field_default` holds default values (JSON in write format) per user, company or everyone; `BaseModel.default_get` applies them between the context's `default_<name>` keys and the field defaults (user > company > everyone; never while modules load) from a per-registry snapshot behind a stamp (`sys_registry_signal` row 4, bumped at commit when a default changes; read from the request's signals or once per transaction), so a `create` costs no extra query in requests. `set_default(model, field, value, scope)` (`user`, `company`, `all`) and `clear_default` are the client API.
- **Outbox and webhooks** (P11.11): `create`, `write` and `unlink` record model events only for models something subscribes to (`registry.event_interest`, built from active `sys.webhook` rows and kept in step through `sys_registry_signal` row 6 like custom fields, so an unsubscribed write costs nothing); custom events come from `env["sys.event"].emit(records, name, payload)`. Events wait on the ORM transaction (`Transaction.events`, grouped by model, kind, changed fields and user) and are written to `sys_event` when it flushes, one `INSERT` for all of them plus a dispatch job (a savepoint that rolls back drops them; a rolled-back transaction sends nothing). `sys.event._dispatch` reads new events in pages (`FOR UPDATE SKIP LOCKED` on PostgreSQL), turns them into `sys.webhook.delivery` rows (one per webhook and batch of `batch_size` events, with the current values of the webhook's `field_names` read once per batch) and queues their sending. A delivery is a POST of `{"webhook", "delivery", "events": [...]}` signed in `Modora-Signature: t=<unix time>,v1=<hex HMAC-SHA256 of "<t>.<body>">`; a failure (network error or non-2xx) is tried again after 30 s × 4ⁿ (at most 6 h) until `max_attempts`, then marked failed; *Send again* restarts it. `sys.webhook.inbound` serves `POST /web/hooks/<token>?db=<name>`: a body signed the same way with the hook's secret (5 minutes of tolerance) calls a method marked `@api.automatable` with the JSON body as the hook's user. Daily crons delete sent events (`events.retention_days`, 7) and deliveries (30 days).
- **Contacts, complete** (P11.14): phone and mobile numbers are stored in E.164 when `phonenumbers` finds them valid, read in the record's country (else the current company's); `create` normalises a batch with one country query and `write` splits records by country. Validation hooks are overridable methods returning problems per record (`_address_problems` on `contact.address.mixin`, `_tax_id_problems` on contacts), checked by constraints. `address_get(kind)` resolves the delivery/billing/other address of a batch in one search: the contact's own, else up the company hierarchy, else the contact. Tax ids and IBANs are stored compact; IBANs pass a per-country length and mod 97-10 check.
- **Personal data** (P11.14): models with `_personal_data = True` get an export (`sys_privacy.personal_data`, served as JSON at `GET /web/personal-data/<model>/<id>`, audited `export`): stored values, One2many children, and every record pointing at it (one search per referencing field or `res_model`/`res_id` model). Erasure (`erase_personal_data`, audited `erase` without the values) calls the model's `_erase_personal_data` (contacts: clear every personal field, delete addresses and bank accounts, archive, set `erased`), then every model's `_erase_references(model, ids, texts)` with the record's names, addresses and numbers (`_personal_texts`, 4 characters or more): `mail.message` and `mail.inbox` replace them with `[erased]` in one `UPDATE` each, followers are deleted; then the records' attachments. References stay, pointing at the anonymous record. A contact linked to a user is refused. The audit log, outbox events and webhook deliveries are history and age out with their retention.
- **Duplicates and merge** (P11.13): `_duplicate_keys = {field: kind}` with kinds `email` (lower/trim), `phone` (punctuation removed; all phone-kind columns compare together) and `name` (`pg_trgm` similarity ≥ 0.6 on PostgreSQL when the extension exists or can be created, else a normalised key); `find_duplicates()` runs one query per kind for the whole recordset (keys computed in SQL with the same rules as in Python), then one visibility search. `merge_records(target, sources)` (base) uses `registry.fields_referencing`: one `UPDATE` per stored Many2one, an insert-missing + delete per Many2many relation table, one `UPDATE` per model with `res_model`/`res_id` (history models excluded), each preceded by the referencing model's `_merge_prepare` hook for unique rows (followers); then fills the target's empty fields, audits (`merge`) and unlinks the sources. Statement count depends on the schema, not on the number of references. JSON-held references (per-company, custom Many2one) are not repointed.
- **Automation rules** (P11.12): `sys.automation_rule` = trigger + condition (a JSON domain) + ordered `sys.automation_action` rows; nothing is evaluated as Python. Triggers: outbox events (created, changed (optionally some fields), created or changed, deleted, custom event: rules subscribe through `registry.event_interest` like webhooks, and `sys.event._dispatch` queues their runs), a time relative to a stored Date/Datetime field (`_run_time_rules`, a cron every 5 minutes, takes the records whose `date ± offset` fell in `(last_check, now]` with one search), or an inbound webhook (the rule's token at `/web/hooks/<token>`, signed body `{"ids": [...]}`). Runs are jobs of at most `batch_size` records, as the superuser, each searching `id in batch` + the condition once and applying every action to the whole batch in one savepoint; a failure is logged (`sys.automation_run`: state, record count, duration, error) and rolled back without failing the job. An action's `_apply` may return a note when it left records out; the run is then logged *partial* with it and its work kept. Base actions: set values (one `write`), call a method marked `@api.automatable` on the records, send them to a webhook; `mail` adds post a message, plan an activity, start a cadence, send an email template. **Loop guard:** a run's context carries the chain of rules running (`automation_chain`), every event a run causes records that chain (`sys_event.chain`), and a rule skips (logging a *guarded* run) events whose chain contains it or holds 5 rules.
- **Actions on records** (P18.3): a `sys.action` of type `server` holds `step_ids`, the same `sys.automation_action` rows a rule has (a row belongs to a rule or to an action, never both), so both run through one `_run_on(records)`. It says where it shows (`in_list`, `in_form`), for whom (`group_ids`: also a row rule on `sys.action`, so others cannot read it), on which records (`condition`, a JSON domain) and as whom (`run_as`: the user, or the system). `get_views` returns the ones the user may run as `record_actions` of the list and the form; the form asks `matching_actions` only when one has a condition. `run(ids)` finds the records as the user with the condition in one search, applies the steps to all of them in one savepoint, logs a `sys.automation_run` with the user, and returns `{state, count, skipped, error, action}`: a failure comes back as a result instead of an error so that its log line is committed.
- **Scripts** (P18.4): `sys.script` holds Python for what typed steps cannot do; it runs as a step (`sys.automation_action` of kind `script`) or as a scheduled action (`sys.cron.script_id`), with the rights of whatever runs it. Nothing runs or is saved unless `Registry.allow_scripts` is set, from the server option `allow_scripts` only. **Who may write one is decided by the request, not by rights:** `create` and `write` pass only when the request being served is the script form's own call, by a member of `base.group_script` (which no group implies), in a browser session signed in to or confirmed within 10 minutes (`sys.session.confirmed_at`, set by signing in and by `/web/session/confirm`, never by a write). So superuser code, rules, actions running as the system, imports, API keys, jobs, scheduled actions and Ora cannot write one; jobs may call only `_run_scheduled` on the model (`_job_methods`). Every version is a `sys.script_version` row that never changes, and each save is audited. `modora.tools.scripts` refuses imports, classes, private names and the cursor on saving (to catch mistakes: it is no sandbox) and runs code with a deadline checked by `sys.monitoring` on the script's own code objects, which costs the rest of the server nothing; on PostgreSQL `statement_timeout` stops a slow query too. `try_code` runs unsaved code with the transaction's `trace` on (which records were created, written, deleted), reads the new values, rolls the whole request back, and reads the old ones.
- **Data model and developer details** (P18.1, P18.2): `sys.model` and `sys.model.field` are read-only in the client too (administrators may only read them; the loader writes them); a model is shown by its description in the user's language and found by that or its technical name; a model's form computes its views, access rules, automation rules and custom fields with one search each. `load_action("model-<name>")` answers a window action on any model the user may read, stored nowhere, so Settings opens records without a menu at a stable address. `sys.model.describe(model, field, view, action)` (administrators) says where what is on the screen is defined; the client asks for it when a detail is opened, so the details cost nothing when off. `sys.access` rows show their `operations` letters as four Booleans, folded into the letters by `create` and `write`. `copy_data` leaves out fields hidden from the user, and `record_details` serves ids, authors and dates.
- **Teams and working time** (P11.15): `org.team` (leader, company, schedule) has `org.team.member` rows (user, `role` member/lead, `capacity` as a share of the team's assignments, `active_assignment`); `team._assignable_members()` gives the members who take assignments. `org.schedule` holds weekly working hours (`org.schedule.hours`: weekday, `hour_from`/`hour_to` in local hours, shown with the `float_time` widget) in an IANA time zone, and holidays (`org.schedule.holiday`, inclusive date ranges). `schedule.add_hours(start, hours)` and `schedule.hours_between(a, b)` take and return naive UTC datetimes and walk the local working intervals converted to UTC day by day (`modora.tools.worktime.WorkWeek`), so a daylight-saving change moves working hours in UTC and a DST day has 23 or 25 hours. Companies have a `schedule_id`; `org.schedule._default_schedule()` is the current company's, else `base.schedule_standard` (Monday–Friday 08:00–12:00, 13:00–17:00 UTC).

`locale` (built in, installed per database with `-i locale`) adds `locale.country` (ISO 3166-1, `locale.country_<alpha-2>`), `locale.country.state` (first-level ISO 3166-2 subdivisions, `locale.state_<country>_<code>`), `locale.currency` (ISO 4217, `locale.currency_<code>`; USD and EUR active) and `locale.currency.rate`, plus `country_id` and `currency_id` (default USD) on `org.company`. Codes and names are read at install time from pycountry, and symbols, decimal places and each country's currency from Unicode CLDR through Babel (NOTICE). A rate is the number of currency units one unit of a reference currency buys on a date; `currency.convert(amount, to, company, date)` uses the latest rate on or before the date (a company's rates win over shared ones, a currency without rate counts as 1) and `currency.round()` rounds half away from zero to the currency's `rounding` or decimal places.


### 5.7 Addons and models of 0.2 (P11–P14, P17, P18)
The names that code, data and external ids rely on; the detailed design is in the section of each feature.

| Addon (built in) | New models and options | Task |
|---|---|---|
| `base` | `sys.audit`, `sys.error` (what failed, see *Errors in the database*), `sys.backup`, `auth.rights` (transient: what a user may do and which rule says so, asked of the same code that decides), `sys.settings` (transient; field options `config_param=`, `implies_group=`, `installs_module=`), `sys.saved_search`, `sys.field_default`, `sys.user_setting` (what a user chose in the client), `sys.search` (the search over everything), `sys.custom_field` (`_custom_fields = True`), `sys.event` + `sys.webhook` (outbox), `sys.automation_rule`, `merge_records`; field options `same_company=True` (Many2one) and `per_company=True`; `@api.automatable`, `@api.batch_action`; `_duplicate_keys`, `_search_fields` | P11, P13 |
| `base` (`org.*`) | `org.team`, `org.team.member`, `org.schedule` (working hours, holidays, business-time arithmetic) | P11.15 |
| `mail` | `mail.message.change` (`tracking=True`), `mail.activity.kind`, `mail.cadence` (+ steps), `mail.inbox`, `mail.route` | P11.1–P11.4 |
| `contact` | `contact.address`, `contact.industry`, `contact.bank_account` | P11.14 |
| `ai` | `ai.provider`, `ai.llm`, `ai.chat`, `ai.chat.message`, `ai.run`; bot user `ai.user_ora`; groups `ai.group_user`, `ai.group_manager`; `@api.tool`, field option `ai=False`; `/mcp` (framework layer: `modora.ai`) | P12 |
| `agenda` | `agenda.event`, `agenda.attendee`, `agenda.series`, `agenda.feed` | P13.10 |
| `base`, `studio` | menus for `sys.model` and `sys.model.field`, actions on records as data, `sys.script` (off unless the server's configuration allows it), and the `studio` addon: changes to views made in the client, stored as `sys.view` extensions | P18 |
| `attribution` | `attribution.campaign`, `attribution.source`, `attribution.channel` and a mixin | P14.1 |
| `crm` | `crm.pipeline`, `crm.pipeline.stage`, `crm.deal`, `crm.deal.label`, `crm.deal.stage_change`, `crm.close_reason`, `crm.capture_form`, `crm.assignment_rule`, `crm.score_rule`, `crm.target`, `crm.forecast_snapshot` | P14 |
| `crm_sales` | links `crm.deal` and `sales.order` (switched on in Settings, §5.11) | P28.4 |

Design choices that hold across these:

- **Generic first.** A feature two apps would need (tracking, cadences, routes, teams, schedules, merge, custom fields, automation) lives in `base`, `mail` or `contact`, never in an app; apps only declare that they use it.
- **Data, not code, at runtime.** Custom fields live in one JSON column per model (no DDL, no registry rebuild); automation rules are a trigger, a domain and a list of typed actions, and the only code they call are methods marked `@api.automatable`. The one exception is `sys.script` (P18.4), for what data cannot express: Python written in the client, off unless the server's configuration allows it, because its author can do whatever the server can. Nothing else a user types is evaluated as Python.
- **Side effects after commit.** Events go to the `sys.event` outbox in the record's transaction and are delivered by job workers (webhooks, automation, notifications), so a rolled-back change sends nothing and a slow receiver never slows a request.
- **History as rows.** Changes that reports need later (field changes, stage changes, forecast snapshots, audit events) are appended as rows in the same batch as the change, so every report is a query, not a replay.
- **AI as a client.** Ora acts with the signed-in user's rights through the public API surface only, and changes data or sends anything out only after the user approves (§9.8). Building without code means data (custom fields, rules), never generated code in a running server: Ora cannot write a script.
- **Batch and query contracts** (§4.5, §11) apply to every new service: tracking, cadences, assignment, merge and automation work on recordsets with a constant number of queries per batch.
- **CRM: one record from first contact to close.** A `crm.deal` starts in a pipeline's qualification stages instead of being converted from another record; stages have a kind (`open`, `won`, `lost`), so several pipelines with their own stages report the same way. Scores and assignments are explainable: each stores the factors or rule that produced it.

### 5.8 CRM
The built-in `crm` addon, with `attribution` beside it (P14). It declares what it uses of §5.6 and §9 (threads, activities, cadences, teams, schedules, merge, custom fields, automation, agenda) and adds only what selling needs. Three generic pieces came with it: **query models** (`models.QueryModel`: a read-only model whose rows are a `SELECT` given by `_query(tables)`, read as a subquery of every search, so reports that union or aggregate models get domains, access rules, pivots and dashboards without a database view), **lanes** (`Many2one(lanes="_method")`: the records that always have a column on a board, in order) and several totals per column (`ui.kanban(sum=[...])`).

| Model | Holds |
|---|---|
| `attribution.campaign`, `.source`, `.channel`, `attribution.mixin` | Where a record came from: `utm_*` parameters or the referrer, matched by a normalised `key`, in at most two statements per kind for any number of entries |
| `crm.pipeline`, `crm.pipeline.stage` | A pipeline has its own stages, currency, team and company. A stage has a kind (`open`, `won`, `lost`), a probability, a forecast category, a gate (required fields, a domain), a limit in days and a cadence |
| `crm.deal` | One record from first contact to close: contact and organisation, owner and team, one-off and recurring value in its currency and in the company's, probability, expected close, labels, attribution, reason |
| `crm.deal.stage_change` | One row per move: from, to, user, time, days spent in the stage left, value then |
| `crm.capture_form` (+ fields), `crm.capture_entry` | Public forms and everything that came in by form, API and email, with what was done with it |
| `crm.assignment_rule` | Domain → team → member, by turns or by open load |
| `crm.score_rule`, `crm.score_model` | Points for a domain; what closed deals taught, per pipeline |
| `crm.target`, `crm.forecast_snapshot`, `crm.forecast` (query) | Quotas, weekly totals, and both beside the open deals |
| `crm.funnel`, `crm.stage_time`, `crm.win_rate` (queries) | The reports |

- **Access.** Four groups, each implying the one before: *Own deals* (`user_id` is the user), *Team deals* (also those of the teams the user belongs to or leads), *All deals*, *Manager* (configuration and deletion). Every rule also asks for one of the user's companies. History, entries and scores follow the deal's rule through a dotted domain; only code writes them.
- **Values.** `value` is what a deal is worth in its first year, in the company's currency: the one-off amount plus twelve months (or one year) of the recurring one, converted at the rate of the day it was last changed. `weighted_value` is `value × probability`. A deal takes its stage's probability and forecast category until somebody sets its own; won is 100 and lost is 0 always. All are stored, so boards, pivots and forecasts sum columns.
- **Moving.** `write({"stage_id": …})` is the only way a deal changes stage (board, status bar, *Won*, *Lost*, automation, Ora). It checks the gate of the stage for the whole batch (one error that names the deals and what each lacks), stamps `date_stage` and `date_closed`, writes one `crm.deal.stage_change` per deal with one `create`, and stops and starts cadences. A stage of another pipeline takes the deal there. The number of statements does not depend on the number of deals.
- **Stale.** `stale_from` (stored) is the last stage change plus the stage's limit; `is_stale` compares it with now, and its search is a comparison on an indexed column.
- **Boards.** Each pipeline has a menu of its own: creating, renaming or archiving a pipeline keeps its window action and menu in step. The board opens with the filter *Current* (`is_current`: open, or closed in the last 30 days): a deal dropped on *Won* stays in sight, and the totals do not add up every deal there ever was. An open deal never has a closing date, so the search looks at `date_closed` alone and an index on stage and closing date answers it (P20.7).
- **Capture.** `crm.deal._capture(entries, …)` is the one way in, for a batch: contacts are found by email, then by phone unless their contact has another email address (the normalised keys of `_duplicate_keys`, served by expression indexes; `records_by_key`), open deals by contact and pipeline; an entry of a known person with an open deal is added to its thread instead of making another. Nobody outside changes a contact that exists, and a stage's gate does not hold entries back. A form is a page at `/crm/form/<token>`, embedded by a script that makes an `<iframe>` and passes on the visitor's address and referrer, so no cross-origin access is granted. The honeypot answers like a success; the limit per address and hour is counted in `auth.throttle`. The API is `POST /crm/intake` with an API key that may use `crm.deal`; email comes through a `mail.route`.
- **Assignment.** A job takes the open deals without owner once per rule, in order: one search with the rule's domain, then members by the lowest `(given + 1) / capacity`, where `given` is the rule's own tally (*by turns*; kept as `given / capacity`, so a new member or capacity counts from then on) or the member's open deals (*by load*), at most `max_open` each. The rule and the time are stored on the deal. A deal that came in from outside has a deadline, `response_due`: the team's `response_hours` in its working schedule. The first message, call, meeting or email activity by a colleague sets `responded_at`; what automation sends does not. The overdue mark is a search, the reaction an automation rule on `response_due`.
- **Follow-ups.** Entering a stage starts its cadence and leaving it stops it, in batch; closing a deal stops them all; what a cadence planned while nobody owned a deal goes to whoever gets it. A thread says whom outside its record is about (`_message_contacts`, a hook of `mail.thread`): the composer offers to email them and an event about the record invites them. Their answer to a meeting is logged on the deal and shown beside its next meeting.
- **Scores.** `score` is the mean of fit and likelihood, or the one of them the pipeline has. Fit is the sum of the points of the matching rules, kept in 0–100. The likelihood is naive Bayes over categorical features (source, channel, campaign, owner, team, country, industry, labels, priority) and binned ones (value, company or person): the nightly training reads one grouped count per feature and stores the log-odds as JSON, with Laplace smoothing and at least 30 closed deals of both kinds. Scores are stored computed fields: they follow what the features read at once, and other fields that rules look at after a job (rules changed) or the night. Each deal keeps its strongest factors, in points, with their labels.
- **Forecast.** Categories are `pipeline`, `best`, `commit` and `closed`. A deal counts on its `forecast_date` (stored, indexed): the day it was won, else its expected close. `crm.forecast` unions the deals (closed ⊂ commit ⊂ best case ⊂ pipeline, and weighted), the targets (`crm.target.month`: one row per month of a target, a person's apart from a team's) and the snapshot of a week ago, so a pivot or graph of all of them is one query. The weekly snapshot is an `INSERT … SELECT` grouped by owner, team, pipeline, month and category.
- **Extending.** `crm_sales` is the reference: what a deal is worth is the sum of `_amounts()`, which a module may change (there, its orders); code that moves deals because the customer decided passes the gates with `crm_gate=False` as superuser.
- **Reports.** They leave out archived deals. `crm.funnel` has a row per stage a deal got to, those it jumped over included: the furthest of them is stored on the deal (`reached_stage_id`, set by every move), so the report does not read the history; `conversion` is 100 or 0 once the deal has left the stage and nothing before, so averages do not count what is undecided. `crm.stage_time` has a row per stay that is over, `crm.win_rate` per closed deal, `crm.label_win_rate` per label of one. Each follows the access of deals by its own owner, team and company columns.
- **What keeps it fast.** Four covering partial indexes (`WHERE active IS TRUE`) answer the sums of boards, forecast, funnel and win rates without reading the deals: each starts with what the report filters or groups by, then `SEEN_BY` (company, owner, team: the columns the access rules ask for), then what is added up. A deal has no index that one of these replaces, since every index costs each write. What deals are scored by is configuration, read once per process and change (`shared()` in `sys.access`, kept under the access stamp): a search for it would write the pending change first and update each deal twice.
- **Targets** on the development server with 1M deals and 2M contacts on PostgreSQL (`pgcrm` suite of `tools/bench`; CI runs it smaller and fails at three times a target, as in §9.9): board first load 300 ms, deal form 60 ms, forecast 500 ms, dashboard 2 s, assigning 10,000 deals 15 s, 50 captures a second, training 60 s.

### 5.9 Catalogue
The built-in `catalog` addon (P27) holds what is sold and bought, what it costs and how it is taxed. It needs only `contact`; sales, purchasing, invoices and the counter build on it.

| Model | Holds |
|---|---|
| `catalog.product` | Goods, services and bundles. A **variant is a product too**, whose `parent_id` is the product it is a variant of: a line, a barcode, a price or later a stock is always about one record of one model |
| `catalog.category` | A tree; found and imported by its path (`Drinks / Hot`) |
| `catalog.attribute`, `.attribute.value`, `catalog.product.attribute`, `.product.extra` | Colour, size: the values, which of them a product comes in, and what some of them cost more |
| `catalog.bundle.item`, `catalog.package`, `catalog.supplier` | The parts of a bundle; boxes with a quantity and a barcode of their own; who supplies a product, under which code and at what price |
| `catalog.unit` | Units. A unit is a number (`factor`) of its base unit, and units with the same base convert into each other |
| `catalog.tax`, `catalog.tax.rule` | Taxes, and which apply to whom |
| `catalog.pricelist`, `catalog.price.rule` | Prices by customer, quantity, period and currency |
| `catalog.document.mixin`, `catalog.line.mixin` | What every document with prices has: lines with product, quantity, price, discount and taxes, and totals. Sales, purchasing and invoices inherit them |
| `catalog.price_check` (+ lines, transient) | *Price check*: what a customer pays for some products and why, without a document |

- **Access.** Every user reads products, units, taxes and prices. *Catalogue / Products* edits products; *Catalogue / Prices and taxes* also price lists, taxes and units. Costs, suppliers and rules with a margin, which would tell the cost, are hidden from everybody else. Variants, packages and price lists are off until switched on in Settings: each is a group that `base.group_user` then implies, and the fields of a feature are only for it. A page of a form whose fields somebody may not read is left out.
- **Variants are made when they are first used.** A product says which values it comes in; nothing is made for the combinations. `product._variants(choices)` finds or makes the variants of a batch in a constant number of statements; a line does it when it is saved with a product and its `option_ids`. A product with options is not sold itself, a line asks for the missing options by name. `(parent_id, variant_key)` is unique, so two people who choose the same variant at once get one.
- **Shared and own.** Name, category, kind, unit, taxes, company and what a variant is sold for (`SHARED`) belong to the product and are copied to its variants whenever they change, in one write: lists, filters and prices read one row and no join. Reference, barcode, cost, picture and archiving are a variant's own. A variant's price is the product's plus the extras of its values.
- **Found** by name, reference or barcode through the search index (§4.6), also by the barcode of a package and the code of a supplier. A code that matches exactly comes first. `find_by_code` answers a scanner: the product and how many.
- **Import.** Products are one file. Variants are rows with *Variant of* (the name of the product) and *Options* (`Colour: Red, Size: L`); attributes and values that do not exist are made. An export has the same columns: a product is found by its name, by its reference and as it is shown, `[CODE] Name` (`_records_named`, which any model may override).
- **Targets** (PostgreSQL, 100,000 products, 80,000 of them variants; `pgcatalog` in `tools/bench`): any search in under 100 ms, 1,000 lines priced in under 500 ms, a document of 1,000 lines created, priced and taxed in under 3 s.

**Taxes.** Percent or fixed (for each unit), in the price or on top, or a group of others; `in_base`: the taxes after it are also paid on it (an excise under a VAT). They need no accounting: accounts are added by `accounting` (P31).
- **Computed for the document, not for the line.** A tax is the rounded tax of the sum of its lines, as electronic invoices ask, and is then shared out over them (§4.6), so lines add up to the document whatever their order. Each line's amount and each fixed tax are rounded first, as they are printed. With taxes in the price, what a customer pays is the price; the price without tax is what is left.
- **One plan.** A set of taxes becomes, per tax, factors of the line's amount and of its fixed taxes (`tax_terms`). Python, SQL (`taxes_select`, for many documents in one statement) and the client only multiply and share.
- **Rules** replace the taxes of a product: by customer, country of delivery (some, home or abroad), business or consumer, category, product and kind. The first that fits, by sequence, decides, and may say what to print (*Reverse charge*). Without one, the product's taxes apply. A batch is decided with one read of the rules. When the taxes that apply are not in the price and those of the product were, the price is taken without them (`price_without`).

**Prices.** A customer's price list, else that of their company, else the default, else the price of the product.
- **One rule per line**: of those whose date and quantity fit, that of the variant before the product, the product before its category, the nearest category before those above it, and those before the rules for everything; then the largest quantity; then the sequence. The rule is a price, a discount on the product's price (shown as such on the line) or a margin on the cost. Rules never add up.
- `pricelist._prices(requests)` prices a batch with a constant number of queries, and every price says which rule gave it: the line keeps `price_rule_id`. A price somebody types stays (`price_manual`) until *Update prices*.
- Quantities compare in the product's unit; prices convert between units and currencies, at the rate of the document's day.

**Left out**: prices below the currency's precision, price lists built on others, rounding taxes line by line, names of products per language (P42), and taxes of countries (P34).

### 5.10 Sales
The built-in `sales` addon (P28) makes quotations and orders. It needs `catalog` and `mail`, and works without the CRM, stock and accounting. A joining module (§5.11) adds what two apps do together.

| Model | Holds |
|---|---|
| `sales.order` | A quotation and the order it becomes are **one record**: `draft` → `sent` → `confirmed`, or `declined`, `cancelled`. It inherits `catalog.document.mixin` and `mail.thread` |
| `sales.order.line` | A product, a section or a note (`kind`); an *optional* item counts once the customer has chosen it |
| `sales.order.version` | What an order said before it was changed: its printed document and its lines |
| `sales.template` (+ lines) | Lines, terms and days of validity to start from |
| `sales.signature` | Who signed, when, from where, and the document as it was signed |
| `sales.send` (transient) | *Send*: to whom, what to say, until when the link works |
| `sales.target` (+ months), `sales.performance` (query) | What people and teams should sell, beside what they sold |
| `mail.link`, `mail.link.mixin` (in `mail`) | Private links to a record, for any app |
| `org.target.mixin`, `org.target.month.mixin` (in `locale`) | What `crm.target` and `sales.target` share |

- **Access.** *Own orders*, *Team orders*, *All orders*, *Manager*, each implying the one before, as in the CRM (§5.8). Lines, versions and signatures follow the order. Costs and margins are for who sees costs in the catalogue (`catalog.group_products`), which a sales manager does.
- **Locked once sent.** What a customer has in hand does not change under them: the content (`LOCKED`, and the lines) of an order that is not a draft is refused by the server, whoever writes. *Change* keeps the version there was, counts `version` up and makes the order a draft again; the link then says that a new version is on its way. A version can be put back.
- **Optional items** have amounts of their own and are left out of the totals until `chosen` (`catalog.line.mixin._counts`). Sections and notes have no product and no amount; a section shows the total of what follows it.
- **Delivered and invoiced** are quantities of a line, typed or filled by *Delivered* and *Invoiced*. The order says from them whether nothing, a part or all is done. `sales_inventory` and `sales_accounting` will write them instead.
- **Expired** is a comparison with `valid_until`, searched on the column; no job changes the state. An expired quotation can still be confirmed by a colleague, not by the customer.
- **For the reports**, an order stores its revenue without tax and its margin in the company's currency. The dashboard and `sales.performance` sum orders; only what is sold by product reads lines, which store the date, state, customer, salesperson, team and company of their order, so that neither the report nor its access rules join it. A covering partial index on what is confirmed answers each without reading the table, and a tile with a `limit` asks for its first rows only. Target: 1 s for the whole dashboard with a million lines (`pgsales` in `tools/bench`).

**Private links** (`mail.link`). `record._link_issue(contact, expires)` makes a random token of 256 bits, stored only as a digest, so an address is shown once and a copy of the database opens nothing. A link has an end and can be withdrawn; an unknown, expired or withdrawn one gets the same answer, which names nobody. It opens `/link/<token>` and nothing else: the page, the printed document and the actions the model offers (`_link_page`, `_link_document`, `_link_action`), run for that one record. Pages are plain HTML made on the server, work without scripts, are not kept by caches or search engines, and send no referrer. What a link did is logged on the record. A link belongs to the company of its record, and only who may see that company sees it in the lists of links.

**Signing.** The customer types a name and may draw a signature. The page carries the version, the total and the options it showed: if any of them is another by then, nothing is signed and the page is shown anew. Signing confirms the order and stores the printed document with the signature on it, its SHA-256, the time, the address and the browser. `sales.signature` and its files refuse every change and deletion, also from the superuser, and a signed order cannot be deleted. It is a simple electronic signature: it says who had the link, not who they are.

**Printed layout.** `org.company` has a layout (`classic`, `band`, `plain` for printed letterheads), a colour and a footer. `report.page(..., company=order.company_id)` puts them on any document, so invoices and purchase orders look alike.

**Left out**: payments and deposits (P32), reservations and deliveries (P37), qualified signatures, and quotations a customer fills in alone (P42).

### 5.11 Connections
A **connection** is a module that joins two apps and holds nothing else (`crm_sales`). Its manifest says so with one sentence on what it changes, shown in *Settings → Connections*:
```python
{"name": "Quotations from deals", "depends": ["crm", "sales"],
 "connects": "A deal makes quotations, is worth what they come to, and is won by the order."}
```
- **Offered, never assumed.** The page lists the connections whose `depends` are installed. A connection cannot be `auto_install`, and it is no application.
- **Off is not uninstalled.** Switching one off gives the module the state `off`: the registry is composed without it, so none of its code runs and no `if` is needed in it. Its tables and columns stay, with their rows in `sys.model` and `sys.model.field`; its required columns on other tables accept nothing meanwhile (or fill in their constant default), and its views, menus, actions, access rules and scheduled actions are put aside: what was active is written to `sys.module.aside` and is active again afterwards.
- **Only the running registry leaves it out.** Upgrades (migrations included), dumps, restores and uninstalls work on it as on any other module (`Loader.stored_registry`), so a connection that was off through a release is as current as the rest when it comes back.
- **On again** takes back what was put aside, fills the defaults of its fields for the records made meanwhile (`sys.module.off_since`), and calls the hook `switched_on`, where the module catches up with what happened without it (`crm_sales`: what deals are worth).
- **Uninstalling** an app that a connection needs uninstalls the connection too, off or not, with what it made. The page says so.
- From the command line: `modora module off crm_sales`, `modora module on crm_sales`.

### 5.12 Approvals
The built-in `approvals` addon (P29.2) asks people before something is done. It is a service: a model inherits `approval.mixin`, and purchase orders and discounts of quotations use it. It needs `catalog` (categories) and `mail` (inbox).

| Model | Holds |
|---|---|
| `approval.rule` | For which documents, from which amount or discount, for which product categories and teams; and who approves: the leader of the team, or people, any one of them |
| `approval.request` (+ `approval.step`) | What was asked, by whom, about which content, and who decided what. One step per rule that fits |
| `approval.substitute` | Who decides for somebody from one day to another |
| `approval.mixin` | What a document says about itself, and the gate before an action |

- **The gate.** `records._approved("action_order")` returns the records that may go on: no rule fits, or an approval of exactly this content is there. It asks for the others. When the last step is approved, the action runs by itself as the person who asked.
- **An approval is for a content, not for a record.** The request keeps a SHA-256 of what was asked (`_approval_content`: partner, currency, lines, prices). A document that changed since has none and is asked for again; one that was opened and closed unchanged is not. While a request waits its document is locked, and whoever asked can take the request back.
- **Rules add up.** Each rule that fits is a step, in their sequence; the next is asked when the one before is done. An amount is the company's, without tax; with categories it is what the lines of these categories come to. One refusal ends the request.
- **Nobody approves their own.** Whoever asked, and whoever the document belongs to (`_approval_owners`), decides no step of it, not as a substitute either, whatever their rights. A leader's own request goes to the people of the rule. When nobody else is left, the request is refused with the rule's name: it never passes by itself.
- **Substitutes** decide beside the person they stand in for, not instead, and the step says for whom. They do not pass it on.
- **Who decides needs no rights on the document.** The request shows its content as it was asked. Its form, its inbox item and the notice on a phone have *Approve* and *Refuse*; refusing takes a reason.
- **No way around.** Documents created in a later state by a client (an import) are refused when a rule fits. Ora decides nothing (`OWN_HANDS`).
- **Out of the way.** The app shows once there is a rule; rules are in *Settings*.

**Left out**: two of three people, limits of a person per month, and approving by answering an email.

### 5.13 Purchasing
The built-in `purchasing` addon (P29) asks suppliers for prices, orders, and follows what is still to come. It needs `catalog`, `mail` and `approvals`, and works without stock and accounting.

| Model | Holds |
|---|---|
| `purchasing.order` (+ lines) | A supplier's answer and the order it becomes are **one record**: `draft` → `asked` → `answered` → `ordered`, or `unchosen`, `cancelled`. It inherits `catalog.document.mixin`, `approval.mixin`, `mail.link.mixin` and `mail.thread` |
| `purchasing.request` (+ lines) | What is needed, asked of several suppliers: it makes one order for each, and compares them |
| `purchasing.send`, `purchasing.receive` (transient) | *Send* to one or several suppliers; *Receive* what came |
| `purchasing.receipt` | What came, when, and who took it in |

- **Access** is that of Sales: *Own orders*, *Team orders*, *All orders*, *Manager*. Buyers read the prices of suppliers; what an order teaches the catalogue is written for them.
- **Comparison.** Rows are the lines of the request, columns the suppliers, amounts in the company's currency. One answer is picked for each row, by hand or by *Cheapest*, *One supplier* and *Fastest*. *Order* turns the picks into one order for each supplier they are from: lines nobody picked stay on the order as `left_out`, outside its total. When every row is ordered, the other answers are `unchosen`. A price a supplier has not given yet is the remembered one, and says so.
- **Suppliers answer** by email, which a buyer types in, or on their private link: price, days and a remark for each line, or that they do not have it. The page carries what it showed; a request that changed meanwhile is shown anew. On the link of an order they confirm it and say when it comes.
- **Remembered.** Ordering writes price, days and currency to `catalog.supplier`, on the row for that quantity. The next order, and the next request, start from it. A price is taken from the row of the supplier with the largest *From quantity* that fits, else the cost of the product.
- **Locked once ordered**, or while its approval waits. *Change* keeps the printed document on the record, counts `version` up and opens it again; what the change makes of the approval follows from §5.12.
- **Expected and late.** A line is expected on the day of the order plus its days, or on the day the supplier named. Late is a comparison with today, searched on the columns: what is ordered, not all there, and expected before today. No job changes it.
- **Received** by hand: *Receive* proposes what is missing, takes less or more, and leaves a receipt. The order shows what is still to come, and *Ask about it* writes to the supplier with these lines. `purchasing_inventory` will write the quantities instead.
- **For the reports** a line stores what it costs in the company's currency, with date, supplier, category, buyer, team and company, as in Sales; a covering partial index answers the overview. Target: 1 s for the dashboard with a million lines (`pgpurchasing`).
- **Shared with Sales.** Lines that are sections and notes, the lock of a document that left the house and the parts of its printed page are in `catalog.document.mixin` and `catalog.line.mixin`; asking on a private link is in `mail.link.mixin`.

**Left out**: requests of employees who do not buy, framework contracts, ordering by minimum stock (P36), bills of suppliers (P32), and orders made from what was sold (P37).

### 5.14 Accounting
The built-in `accounting` addon (P31 to P33) keeps the books. It needs `contact`, `catalog` (for its taxes) and `mail`; sales, purchasing and the counter write into it through joining modules (§5.11). P31 is the ledger, which everything after it only adds entries to.

| Model | Holds |
|---|---|
| `accounting.account` | An account of a company: code, name and `kind` (bank and cash, customers, fixed assets, suppliers, equity, income, costs …), from which follow its `nature` (asset, liability, equity, income, expense) and its place in the reports |
| `accounting.journal` | Entries of one sort (general, sales, purchases, bank, cash), with a code of their own in the numbers, and the end of its chain |
| `accounting.entry` (+ `accounting.entry.line`) | One booking: a day, a journal and lines with debit or credit. `draft` → `posted`, and nothing after that |
| `accounting.reverse` (transient) | *Reverse*: the day, the reason, and whether a corrected draft is wanted |
| `accounting.check` | What a check of the chains found, journal by journal |
| `accounting.match` (+ `.part`) | Lines that settle each other, how much of each, and the entry of the exchange difference |
| `accounting.settle`, `accounting.valuation` (transient) | *Settle* open lines, and value other currencies at the end of a period: both show first what they would do |
| `accounting.dimension` (+ `.value`, `.share`) | Projects, departments, cost centres, and which part of a line is whose |
| `accounting.start` (+ steps, transient) (P31.3) | The guided start |

- **Access.** *Read*, *Bookkeeper* (writes and posts entries) and *Manager* (also accounts, journals and checks), each implying the one before. Everything belongs to one company, its accounts and journals too.
- **Posted is final.** A draft is a working paper: it may be unbalanced, changed and deleted, and has no number. Posting needs lines that balance, accounts and a journal in use, and gives the number. After that nothing of what was booked changes. A mistake is taken back by *Reverse*, a second entry with debit and credit exchanged, which names the first; an entry is reversed once. Contacts, accounts and journals that posted entries name can be renamed and archived, not deleted and not merged into others.
- **Three layers say so.** (1) The models refuse with a sentence a person understands, the superuser included. (2) The database refuses with triggers (`models.Guard`, §4.6), whoever writes: an entry that is made posted, or is posted without lines or unbalanced, any later change or deletion of it, and lines added to it, changed or removed. (3) A chain of hashes shows what was changed by somebody who switched the triggers off.
- **What is sealed** is what was booked: number, day, journal, reference, text, contact, and each line's account, contact, text and amounts. What the ledger learns later (paid, matched) and custom fields are beside it. A line also stores the day, state, journal and company of its entry, for the reports (§5.10); the guard lets these be only what the entry says.
- **Numbers without gaps.** A number is given when an entry is posted, in the same transaction, one after the other for a journal and a fiscal year: `GEN/2027/00001`. Posting locks the row of the journal, so two people posting at once in one journal take turns (the second transaction is run again), and a posting that fails leaves no gap. An entry that was never posted had no number to lose.
- **The chain.** Each posted entry has a `position` in its journal and a SHA-256 over what is sealed and the hash before it. Empty values are left out of it, so a field added later does not change old hashes, and each hash begins with the version of its recipe (`1:`). The journal keeps the last position and hash, so a missing end is noticed too. *Check the entries*, and a scheduled action every week, compute the chains again in batches and tell the managers what does not fit: a changed entry, a gap, an entry that does not balance. The hashes need no secret, so somebody with the rights to the database and time could compute a whole new chain: the last hash is shown with each check to be written down outside the system, where it would show that as well.
- **Balanced, in which precision.** Amounts are the company's currency and compared in its units (§4.6). The trigger compares sums with a tolerance of half of 0.0001, which is exact for every currency of ISO 4217 and lets SQLite, which has no decimals, answer the same.
- **The currency of a company** cannot change once it has posted entries.
- **Currencies.** A line in another currency keeps its amount (signed like `balance`) and currency beside debit and credit, which are at the rate of its day unless they are given. Both are sealed. A missing rate is an error, never 1. Rates of many lines are read in one query (`models/rates.py`) and converted exactly (`amounts.convert`).
- **Matches.** Lines of accounts with `open_items` are open until other lines settle them. A match holds a *part* of each of its lines, in the company's currency and in that of the line; the parts of a match add up to zero in the company's currency, and what is open of a line is the line less its parts. The arithmetic is a pure function (`models/settling.py`): the oldest first; a debt is settled in its own currency, and a payment in another one is worth what the rate of the later day says. Each match, also of a part of an invoice, books its exchange difference at once, as an entry that belongs to the match. Undoing a match deletes it and reverses that entry. Settled lines keep their entry from being reversed until then, and an entry and its reversal settle each other.
- **Valuation at the end of a period.** What is open at the end of a day (lines up to it, less the parts settled by then) and the balances of banks in other currencies are valued at that day's rate. One entry books the differences and is reversed on the next day, so matches never see them, and a second run finds nothing to book.
- **Dimensions.** A company makes its own, with values, and may need one on lines of income and costs or on all. A line is shared out among the values of each in percent, which add up to 100 when it is posted, and the parts add up by `amounts.split`. Shares say whose a cost is and nothing of what was booked: they are not sealed, may be corrected later, and are in the audit trail.
- **Starting** (P31.3). Steps that can be left and taken up again: country, fiscal year, chart of accounts (a small general one, or that of a country package, P34), taxes with their accounts, banks, opening balances and open invoices from files. The opening entry is posted when it balances.

**Left out of P31**: invoices and payments (P32), reports, lock dates and closing (P33), countries (P34), approval of entries, and one chart for several companies.

---

## 6. Views

### 6.1 Pipeline
```mermaid
flowchart LR
    V["@view methods<br/>ui.form(...)"] -- install/upgrade --> T["ui node tree<br/>(validate: fields exist, names unique)"]
    T --> J["sys.view row<br/>own arch (JSON), inherit_id, mode, priority"]
    J -- first read --> M["combine primary + inherited (xpath), validate"]
    M --> E["expression compiler<br/>invisible / readonly / required / domain → JSON AST"]
    E --> K["cache (view, registry seq, lang)"]
    K --> F["get_views RPC → React"]
```
Each view row stores **its own** arch, and the combined result is computed when read and cached. Installing or uninstalling modules in any order stays correct. Combining a 150-node form with 180 inheritances costs about 30 ms (13 ms in the lxml benchmark of §12), once per cache fill.

### 6.2 Defining views
```python
from modora import models, ui, view

class ShopOrder(models.Model):
    _name = "shop.order"
    ...                                          # fields and methods (§4.1)

    @view(id="order_list", type="list")          # external id: shop.order_list
    def _view_list(self):                        # runs at install/upgrade only; `self` holds no records
        return ui.list(
            ui.field("name"), ui.field("date"), ui.field("customer_id"),
            ui.field("amount_total", sum="Total"),
            ui.field("state", widget="badge"),
        )

    @view(id="order_form", type="form")
    def _view_form(self):
        return ui.form(
            ui.header(
                ui.button("action_confirm", string="Confirm", class_="md-primary",
                          invisible="state != 'draft'"),
                ui.field("state", widget="statusbar"),
            ),
            ui.sheet(
                ui.group(
                    ui.group(ui.field("name"), ui.field("customer_id"), name="main"),
                    ui.group(ui.field("date"), ui.field("amount_total"), name="totals"),
                ),
                ui.notebook(
                    ui.page("Lines",
                        ui.field("line_ids",
                            ui.list(ui.field("product"), ui.field("quantity"), ui.field("price"),
                                    ui.field("subtotal"), editable="bottom")),
                        name="lines"),
                ),
            ),
        )

    @view(id="order_search", type="search")
    def _view_search(self):
        return ui.search(
            ui.field("name"), ui.field("customer_id"),
            ui.filter("draft", "Draft", domain=[("state", "=", "draft")]),
            ui.group_by("customer_id"),
        )
```

A view method runs when its module is installed or upgraded, on an empty recordset of the model, and returns a tree of `modora.ui` nodes. Keyword arguments become attributes (a trailing underscore is dropped, `class_` → `class`; `None` is left out) and attribute values are JSON values. The tree's JSON form, `{"tag", "attrs", "children"}`, is what the client receives. View methods are never callable over RPC.

- **`@view` options:** `id` (the external id is `<module>.<id>`), `type` (`list`, `form`, `search`, `kanban`, `pivot`, `graph`, `calendar`, `activity`, `dashboard`; an inheriting view takes the type of the view it inherits), `inherit_id` (`module.name`, or `name` in the same module), `mode` (`extension`, the default with `inherit_id`: changes to the inherited view; `primary`: a view of its own, which with `inherit_id` starts from the inherited architecture) and `priority` (default 16; among the primary views of a type the lowest opens first).
- **Collection:** the registry collects the `@view` methods of each model definition into `registry.views`, by external id. A definition must belong to an addon, abstract models have no views, and each definition runs its own method, so an extension may reuse a method name without replacing the other module's view.
- **Validation** (`modora.views.validate`, when a primary view is built; an inheriting view is checked once combined with its parent, §6.3). Errors name the view and the path to the node: `shop.order_form: form > sheet > group[main] > field[nope]: shop.order has no field 'nope'`.
  - Tags per view type: forms use `header`, `sheet`, `group`, `notebook`/`page`, `field`, `button`, `separator`, `label`, `div`; lists `field`, `button`; search views `field`, `filter`, `group_by`, `separator`; kanban cards `field`, `button`, `div`, `separator`; pivots, graphs, calendars and activity views only `field`. `header` and `sheet` appear once, directly under `form`, and pages only inside notebooks.
  - Attributes are checked per tag and view type, and so are their values: `invisible`/`readonly`/`required`/`column_invisible` take a boolean or an expression (§6.5), `domain`/`filter_domain` a list or an expression, `context` an object or an expression, `options` an object.
  - Fields must exist on the model. One2many and Many2many fields of forms and kanban views may hold `list`/`form`/`kanban` subviews, checked against the comodel. `sum`/`avg` need numeric fields, search fields must be searchable, and `group_by` and `default_group_by` need stored, groupable columns, as do the groupings of a pivot or graph; a field there has a `role` (`row`, `column` or `measure` in a pivot, `group` or `measure` in a graph; without one it groups rows, or the graph), an `interval` when it is a date and an `aggregate` when it is a measure (a number). A calendar names the fields it places records by: `date_start` and `date_stop` (stored, both dates or both datetimes), `all_day` (a Boolean beside datetimes) and `color`; its fields with `filter=True` are Many2one, Many2many, selection or Boolean.
  - Buttons call a public method of the model (`type="object"`, the default) or name an action's external id (`type="action"`).
  - Each `(tag, name)` pair appears once per view, because inheritance selects nodes by name. Buttons are exempt, and subviews have their own scope.
- **Views of lines.** The records of a One2many or Many2many field (its *lines*) are shown by views of their model, chosen per type (`list`, `kanban`, `form`):
  ```python
  ui.field("line_ids", ui.list(…), ui.kanban(…), ui.form(…), mode="list,kanban")   # written in place
  ui.field("line_ids", views={"list": "shop.line_list", "form": "shop.line_form"}) # views that exist
  ```
  A view in place wins over a named one (`views`, by external id), and a type with neither has the comodel's default view (§6.3, *Reading*). `mode` names which of `list` and `kanban` show and in what order, the first at once; without it, the list. The `form` is the one a line opens in. A view in place may use `parent.<field>`; a stored one may when it names the model that has the lines (`ui.form(…, parent="shop.order")`, checked like any name), and opened alone it has no parent: such names are then `null`. The default views are used where a field shows lines: a One2many, or a Many2many with views, a `mode` or the widget `many2many_list` (otherwise it shows tags), and not for the widgets of addons, which get only the views given.
  - A named view must exist, be a primary view of that type and belong to the comodel. That is checked once the data of all modules is loaded, for the views of the modules being installed or upgraded, with the path to the field as for any other mistake. If the view goes later (its module is uninstalled), the field shows the default view and a warning is logged.

### 6.3 Inheriting views from another module
```python
class ShopOrderDiscount(models.Model):           # addons/shop_discount/models/order.py
    _inherit = "shop.order"
    ...                                          # discount fields and computes

    @view(id="order_form_discount", inherit_id="shop.order_form")
    def _view_form_discount(self):
        return ui.inherit(
            ui.after(ui.field("amount_total"), ui.field("discount")),
            ui.xpath("//page[@name='lines']//list", position="inside")(ui.field("discount_line")),
            ui.attributes(ui.field("customer_id"), readonly="state != 'draft'"),
        )
```
Positions: `before`, `after`, `inside`, `replace`, `attributes`. `ui.move(target)` among the nodes of a change takes a node of the view from where it is. Select by `name=`, because visible strings are translated.

- **Targets.** `ui.after(ui.field("amount_total"), …)` selects the node with that tag and `name` (`for` for labels) outside subviews, as the XPath `//field[@name='amount_total'][not(ancestor::field)]`. Every change must select exactly one node. These generated selectors are matched in Python; any other `ui.xpath` expression runs on an lxml copy of the tree, so lxml (which enables the GIL on free-threaded builds) is loaded only for views that need it. `replace` without nodes removes the target; the root can only be replaced by one node of its tag.
- **Modes.** An `extension` view (the default with `inherit_id`) changes the view it inherits wherever that view is shown. A `primary` view with `inherit_id` is a view of its own: it starts from the parent's combined architecture, applies its changes and has its own extensions.
- **Storage.** The module loader stores each module's views as `sys.view` records before the module's data files (external id `<module>.<id>`, `name` = that id, `arch` = the view's own tree or changes), so upgrades rewrite them, views a module no longer defines are deleted and uninstalling a module removes its views. After an install or upgrade every primary view of the models involved is combined and validated, and an error names the extension that broke it.
- **Combining** (`modora.views.inheritance.combine`): the primary architecture, then its extensions in `(priority, id)` order, each directly followed by its own extensions; the result is validated (§6.2) and its expressions compiled (§6.5).
- **Reading.** `get_views` returns, per requested type, the given view (`sys.view` id or external id) or the model's first active primary view by `(priority, id)`, falling back to a view generated from the fields. The combined, compiled architecture is cached in the registry per `(model, type, view, lang)`; the cache is dropped when a `sys.view` record changes in the process, and with the registry when modules change (other workers rebuild theirs on the registry signal). The cached tree is then copied without the fields the user may not read, and the fields of the models of subviews are returned with the model's.
- **Views of lines** (§6.2) come in the same answer: those in place are the field's children; the named and default ones are in `subviews`, each once, and the field's `views` hold their keys by type. They are combined like any view, so the extensions and the studio's changes of a view apply wherever it is used. The views that these need for their own fields are added until none is missing, one query for each level of nesting, whatever the number of fields and views. A line form that no module defines is not made up by the server: the client uses the list's columns. The client links them back into one graph, which may be a circle (a contact's people are contacts), so views are walked field by field and never through a field's children.
- **Rights.** With its fields, each model carries `access`: what the user may do with its records, `{"create", "write", "unlink"}`, each true or false by the model permission, or `"some"` when a record rule narrower than the one for reading decides for each record; `record_access()` then answers `{"write", "unlink"}` for given records. The client offers what these allow (§10); the server checks every call whatever the client shows.

### 6.4 View types
Phase 1: `list`, `form`, `search`, `kanban`. Phase 2 (PLAN P13): `pivot`, `graph`, `calendar`, `activity` and `dashboard` (done). Later: `gantt`, `map`, `hierarchy`. An unknown widget falls back to the default widget for the field type, and the build logs a warning.


### 6.5 Expressions
`invisible`, `readonly`, `required` and `column_invisible` take a boolean or an expression over the record shown; `domain`, `filter_domain` and `context` take a value or an expression that builds one. The syntax is a small subset of Python expressions: literals (strings, numbers, `True`, `False`, `None`, lists, tuples, objects with string keys), field names, `parent.<field>` (the record holding a subview), `id`, `uid`, `today` (`YYYY-MM-DD`), `self` (the searched text, in a search field's `filter_domain`), `not`/`and`/`or`, comparisons (chains too), `in`/`not in`, `+ - * / // %`, unary minus, `a if test else b`, `len(x)`, `context.get(key[, default])` and `context[key]`.

```python
ui.field("customer_id", readonly="state != 'draft'", domain="[('country_id', '=', country_id)]")
```
`modora.views.expressions.parse` turns each expression into a JSON tree when the view is validated and stored (Python's own parser reads it; nothing is executed). The client evaluates the tree without parsing:
```json
{"op": "!=", "args": [{"var": "state"}, {"lit": "draft"}]}
```
Nodes are `{"lit": value}`, `{"var": "name"}` (`"parent.name"` too), `{"ctx": key, "default": node}` and `{"op": …, "args": […]}` (`not and or == != < <= > >= in not_in + - * / // % neg pos if len list`, and `dict` with `keys`). Validation checks that every name is a field of the model (of the parent model for `parent.*`; search views have no record). Values are JSON values as the client holds them (a Many2one is its id or `false`, an x2many a list of ids). Where JavaScript and Python disagree the rules are fixed: booleans equal only booleans, ordering compares two numbers or two strings (anything else is false), `//` and `%` floor like Python, and an operation on unsuitable values (`1 + "a"`, `1 / 0`) gives `null`. `modora.views.expressions.evaluate` is the reference evaluator, and `packages/modora/tests/views/expression_vectors.json` holds the vectors that both it and the client's evaluator must pass.

### 6.6 Changes made in the client (the studio)
The built-in `studio` addon (P18.5) lets people of the group *Customize screens* (`studio.group_studio`, which administrators have) change forms, lists, boards and searches for everyone, without a module. A change is data, never code.

- **One extension per view.** All changes to a primary view are one `sys.view` extension marked `custom`. `combine` applies it after every module's extension, whatever its priority, and only to that view: a view derived from it (§6.3, a primary view with a parent) starts from what the modules define. It uses the positions of §6.3 and selectors that name their target (`//field[@name='email'][not(ancestor::field)]`), plus `ui.move(target)`, which stands for a node that is already in the view and is taken from where it is (modules may use it too). The combined view is cached like any other, so showing it costs no query and no time.
- **Operations.** `studio.customization` (one per view) holds what was changed as a list of operations: `add`, `move`, `change`, `remove`; `restore` takes changes back. The client sends operations, never a view: the server checks each (`studio/operations.py`: which tags may be added, which attributes set), merges it with those already made so the list stays short, and makes the extension from the list. Conditions (`invisible`, `readonly`, `required`) come as domains of simple comparisons on the record and become expressions (§6.5) on the server; nobody writes an expression in the client.
- **Versions.** Each save is a `studio.version`; *undo* goes to the version before, and *Back to the original* is a version without operations, so it can be undone. A save names the version it started from; a newer one is a conflict, not a silent overwrite.
- **Custom fields.** `ui.custom_fields()` stands for a model's custom fields. A field the view names itself is not repeated there, and before the changes of the studio are applied the placeholder gives way to the fields, so each can be moved, changed or removed.
- **A view no module defines** (generated from the fields) is stored when it is first customized, and made again from the fields at every upgrade.
- **When modules change.** After an install, upgrade or uninstall, and when a custom field is deleted, each customization is made again, operation by operation, on the view as it is now. An operation that no longer fits (the field is gone, a module's extension already did it) is left out, kept in `broken` with the reason, and administrators find it in their inbox; the others stay. It is tried again at the next change, so it returns with the field it was about. If an extension still does not fit when a view is read, the view is shown without it and a warning is logged: a customization never breaks a screen or an upgrade.
- **Lists, boards, searches.** The same operations on other views: which attributes may be set depends on the tag (`sum`, `optional`, `default_order`, `default_group_by`, …). A filter's `domain` is checked against the model's fields; the rules it was made from (`rules`) are kept for the editor in the operation, not in the view.
- **Buttons** (P22.2). A button added in the studio is a node that only says how it looks and what it does; the doing is always a `sys.action`, because that is what the server checks. In the operation:
  ```json
  {"tag": "button", "attrs": {
    "name": "studio_button_1", "string": "Mark as reviewed", "icon": "check", "class": "md-primary",
    "confirm": "Mark it as reviewed?", "groups": [3], "only": {"when": [["custom_reviewed", "=", false]]},
    "does": {"kind": "run", "steps": [{"kind": "set_values", "values": {"custom_reviewed": true}}]}}}
  ```
  | `does` | Settings | What it becomes |
  |---|---|---|
  | `run` | `steps` (values to set, or a method marked `@api.automatable`), `run_as` | a `server` action |
  | `open` | `model`, `link` (its field that points at this record), `domain` (with the editor's `rules`), `views` | a `window` action; with `link`, its domain has `active_id` |
  | `print` | `report` | a `report` action |
  | `link` | `url`, with `{field}` for values of the record | a `url` action |
  | `action` | `action`: one that exists | that action, as it is |

  - **Made from the operations.** The actions are made with the extension, each time it is made (`_refit`), so versions, undo and *Back to the original* cover what a button does and who may press it. They belong to the customization (`sys.action.customization_id`, `button`), are offered nowhere else (`in_list` and `in_form` are off) and go with their button. A preview makes none.
  - **In a view** the button names its action beside its own name: `ui.button("reviewed", type="action", action="contact.action_reviewed")`. The studio writes `action-<id>`, as addresses do; modules write an external id.
  - **Who and for what** is the action's own `group_ids` and `condition`, never only the button's. `get_views` leaves out every button and counter whose action the user is not offered, and `only` becomes `invisible` on the button, so it follows the record while it is edited. Pressing it asks the server again: `sys.action.run` for `run`, `load_action` for the others, which refuse a user outside the groups and a record that does not meet the condition. For `open` and `link` the condition is about the record the button is on (`from_model`), not those that open. A chosen action keeps its own groups, condition and question, which are changed in Settings; the button may only be shown to fewer.
  - **What a button does not protect.** Printing a report or opening a list is also possible without the button, with the rights of whoever does it: hiding the button hides no records.
  - **Who may make one.** Everybody who customizes screens adds buttons that open, print, link or use an action that exists. `run` with steps of its own, and its groups, condition and rights, need the right to make actions (administrators): the button works with the rights of whoever presses it, or with every right.
  - **Where.** In a form's `header`, in its body, and in the rows of a list. A form without a `header` (or, for counters, `stat_buttons`) gets one from the extension; when a module adds its own later, the buttons go there.
- **Counters** (P22.3) are `stat_button`s with `does: {"kind": "open", "model", "link", "domain"}`: the records of `model` whose field `link` (a stored Many2one or Many2many) points at this one. Each is a `window` action, `counts=True` on the node asks for its number (modules may use it too, instead of a computed field), and the form asks for all of them at once: `sys.action.count_related(actions, active_id)` evaluates the domains the actions would open, groups them by model and reads each model with one query (`count(*) FILTER (WHERE …)`), under the reader's rules and with the same active filter as the list. So the number is the length of the list that opens, for every user. A model the user may not read has no counter.
- **Nodes of the views of lines** (P22.4). An item, target or node inside a view that a field holds in place says where it is: `{"tag": "field", "name": "quantity", "in": "line_ids/list"}`, one `field/type` per level (`"line_ids/form/tax_ids/list"`). Its selector counts the fields around it: `//field[@name='line_ids'][not(ancestor::field)]/list//field[@name='quantity'][count(ancestor::field)=1]`, matched in Python like the others. What may be added to and set in the view inside is what its type allows anywhere else.
  - **Whose view it is.** The studio changes lines where the view is in place. A field that shows the default view of the related model, or a named one, offers the choice: change that view, wherever it shows (`studio/places.py` finds the forms and screens that show it, and the editor names them first), choose another (`views`, by external id), or make one of its own.
  - **`{"op": "own", "item": FIELD, "type": "list"}`** puts the view the field shows now in place, as the modules define it, for later operations to change. The operation holds no copy: the extension gets the nodes each time it is made. `restore` on the view in place (`{"tag": "list", "in": "line_ids/list"}`) takes back `own` and everything changed in it.
- **Other kinds of views** (P22.5). Calendars (`date_start`, `date_stop`, `all_day`, `color`, fields and filters), pivots and graphs (fields with `role`, `interval`, `aggregate`; the chart's `type`, `stacked`) and dashboards (`kpi` and `tile`, a tile holding one graph, pivot or list) take the same operations. The nodes inside a tile are named with `in` too: `"in": "tile:tile_open/list"`.
  - A model without such a view starts from the one made from its fields. `offered` on the root of the view (`{"op": "change", "item": {"tag": "calendar"}, "set": {"offered": true}}`) adds the type to the window actions of the model that show a list or board: `load_action` appends it, the rows of `sys.action` stay as their modules define them. The client's list and board editors offer the types a model does not have yet.
  - A new dashboard is a `sys.view` of its own, a window action that names it (`sys.action.view_id`: the view of the action's first type, for models with several) and a menu, all made by *New menu* and deleted with it. It starts with one number, the records of its model (`_default_arch`), and never takes the place of a module's own dashboard (`priority`). Its tiles are of any model; one of another model opens `model-<name>` when it is pressed. Only numbers and tiles with a `name` can be changed, so modules name theirs; `get_views` leaves out a tile whose model or measure the reader may not read, and each tile reads with the reader's rights.
- **After an upgrade.** Every operation is tried again on the views as they are now. What becomes of each kind:

  | Change | Kept while | Otherwise |
  |---|---|---|
  | A button that runs steps | its place is there, the fields and methods of its steps exist | off with its action, told to administrators; back when they return |
  | A button that opens, prints or links | its place, model, report and fields exist | the same |
  | A button for a chosen action | the action exists | the same; deleting the action in Settings leaves the button out of the view at once |
  | `groups`, `only`, `confirm` | with the button; a group that is gone is dropped, and a button whose groups are all gone is off (never open to everyone) | |
  | A counter | the linking field exists and points at this model | off, the others stay |
  | A change inside lines | the field holds a view in place with that node | off; if the module moved the view out of its form, until `own` puts it back |
  | `own` | always: made anew from the related model's view of now; if the module brings a view in place itself, that one is used | |
  | `views` of a field | the view exists | the default view shows (§6.2) |
  | Dates, measures, tiles | their fields and models exist | off, one by one; a calendar without its date is the module's (or the generated) one |
  | `offered` | the model has the action | nothing to offer |
- **Menus.** `sys.menu` rows stay as their modules define them. `studio.menu` keeps, per menu, only what is different (`name`, `parent_id`, `sequence`, `hidden`, `group_ids`), put on the rows when menus are loaded (`_menu_rows`), so an upgrade overwrites nothing and restoring is deleting a row. A menu made here is a `sys.menu` with its own action. Moving a menu below itself is refused, and one whose parent is gone is shown where its module has it.
- **As an addon** (P18.8). `studio/export.py` writes custom fields, extensions, primary views no module defines, actions, rules, menus and (when asked) scripts as data files, records named by external ids only. A condition on a record becomes `Format("industry_id == {0}", [Ref("contact.industry_energy")])`. What needs a record without an external id, or a webhook, is left out whole and listed: half a rule does something else. The export needs `base.group_admin` (scripts: `base.group_script` too), and scripts are written by the module loader only while it loads data files (`loading_module()`), since whoever installs an addon runs its Python anyway.
- **Without any.** `?studio=off` in the client's address (context key `without_customizations`) shows every screen as the modules define it. Uninstalling the addon removes all changes.
- **Other processes** learn of changed views from a stamp (`sys_registry_signal` row 7), read with the others at the start of each request.

---

### 6.7 Fields made in the client
A row of `sys.custom_field` is a field of a model, made without a module, DDL on the table or a new registry (P11.10, P26). §4.6 says how values are kept; this section says what a definition may hold.

**Its model** is a link, `model_id`, chosen by the name people know, with the technical name beside it in `model`. The name is what counts: definitions are read, exported and written in data files by it, and it stays when the module of the model is uninstalled, which deletes the row of `sys.model` and empties the link. The loader sets the links again from the names whenever it writes `sys.model` (`_link_models`), so a field is back when its module is. Given one of the two, `create` finds the other. The model a link field points to is kept the same way (`relation_id`, `relation`).

**Kinds and where their values are.**

| Kind (`field_type`) | Field | Value |
|---|---|---|
| `char`, `email`, `phone`, `url` | `Char`, shown with the widget of that name | key of `custom` |
| `text`, `html` | `Text`, `Html` | key |
| `integer`, `number`, `monetary` | `Integer`, `Float`, `Monetary` | key (a JSON number) |
| `boolean`, `selection`, `date`, `datetime` | the same | key (dates as ISO text, times in UTC) |
| `many2one` | `Many2one` | key: the id |
| `many2many` | `Many2many` | key: a list of ids, no relation table |
| `binary`, `image` | `Binary(attachment=True)` | `sys.attachment`, as for any file field |
| `one2many` | `One2many` | none: the records whose link `inverse_name` (a module's or a custom one) points here |
| `related` | the kind of the field at the end of `related` (`customer_id.country_id`) | a formula that is only a path; files and lists of a linked record are read live |

- **`Field.keyed`** says that a value is a key of `custom`: such a field is searched, sorted, grouped and added up in SQL. `Field.custom` only says that the field was made in the client. Links in keys have no foreign key, so a deleted target is left out when read, and a merge of records moves them.
- **`custom` itself is private.** Its keys may belong to fields only some groups see, so the column is never read, written or described over an API; the fields are.
- **`Field.widget`** is the widget a view uses when its node names none (`email`, `image`).
- **Amounts** are rounded to the currency of `currency_field` (a link to `locale.currency`, by default `currency_id`), else to that of the company.

**Formulas** (P26.2, `modora.orm.formulas`). A field with a `formula` is computed and never written. The syntax is that of §6.5, read by the same parser, with more to say:
- **paths** through links: `customer_id.country_id.code`. Through lists they give all values: `line_ids.quantity`;
- **lines**: `sum(line.quantity * line.price for line in line_ids if line.quantity > 0)`, one `for` over a list of records;
- **functions**: `sum avg min max count any all`, `round abs floor ceil`, `text upper lower join`, `date year month day weekday add_months`, `len`; `today` and `now`, with or without brackets. A date plus or minus a number is a date, and the difference of two is a number of days: whole ones when either is a day, so `today - date` is the same at any hour, and with a part of a day between two moments.

Formulas have **types**. They are checked against the models when saved, so a mistake is a message at the field and not an empty column: an unknown name, a text times a number, a result the field cannot hold. Values follow §6.5 (an operation on an empty date, or a division by zero, gives an empty result), except that an empty text adds nothing to another. The server alone evaluates them, for forms being edited too (`onchange`), so there is one result. They become Python closures; nothing is passed to `eval`, and no name leads out of the record's fields. They read as superuser, like any stored computed field: a formula shows what its author chose to show. So whoever saves one must be able to read every model and field on its paths.

- **What it depends on** is read from its paths and becomes triggers of the registry like `@api.depends`: a change of a line, a customer or another formula marks the records it concerns.
- **Stored** (the default): the result is a key of `custom`, so it filters, sorts, groups and adds up. The flush merges the results of a batch into the column. `today` and `now` are refused, since nothing would change the stored value tomorrow. **Live**: computed when read, may use them, cannot be filtered or grouped.
- **Recompute.** A new or changed stored formula is computed at once for up to 1,000 records, else by jobs of 5,000 records, each queueing the next, so that no transaction is long. `calculating` tells that it is not finished.
- **Circles** are refused with their path (`Total → Margin → Total`), through links and lines too.

**Rules of a field** (P26.3).
- *Required* is checked when people write (forms, import, APIs), not when the server does for itself (an email that becomes a contact must not be lost for a field someone added). Records from before are asked for the value the next time their form is saved: the form does that, for the fields it shows, so a button, a drag or an API that writes something else still works on them. A field that a user may not see is not asked of them.
- *Unique* is a unique expression index on both databases; it is refused while values are there twice, with those values. Copies leave the field empty.
- *Read-only* fields show their value and default. *Default* is a value of the field's kind or a formula that reads no record, as a new one is empty: `now()`, `today + 30`, `add_months(today, 1)`. What cannot be a value of the kind is read as a formula; a text could be anything, so there a formula begins with `=`. Days are those of the user. *Groups* are those of `groups=`; a group without an external id is written `#<id>`. A group that fields are only for cannot be deleted: everyone would see them.
- A name without `custom_` gets it. A formula is shown and asked for once *Computed by a formula* is on (`by_formula`, not stored), which a field holding what people entered does not offer.
- What may be written is told by the engine itself: `formula_help` completes and checks a formula or a default value while it is typed (option `default`: only what works without a record), and `formula_guide` lists it all for the *Help* tab, from `FUNCTIONS`, `ALONE` and `SECTIONS` of `modora.orm.formulas`. A new function has to be in a section, or a test fails.
- What cannot change later: the model, the name, the kind and the target. A field that a formula or a list reads cannot be deleted.

**After an upgrade** each definition is checked again against the models as they are. One that no longer fits (a field its formula reads is gone) keeps its values, read-only, and says why in Settings (`problem`); nothing fails to load.

**Models.** `_custom_fields = True` is set on every model of the business apps that people fill in, lines included; a test holds the list of the others with the reason.

**Left out**: formulas in the browser, formulas over more than one list at a time, indexes for lists of links, and defaults that are records (users set those from the form).

## 7. Data records

```python
# addons/shop/data/sequences.py
from modora.data import record, ref

NOUPDATE = True                           # loaded on install, not overwritten on upgrade
RECORDS = [
    record("seq_shop_order", "sys.sequence", name="Shop Order", code="shop.order", prefix="SO", padding=5),
]
```
```python
# addons/shop/demo/orders.py
from modora.data import record, ref, Command

RECORDS = [
    record("demo_order_1", "shop.order",
           customer_id=ref("contact.demo_alice"),
           line_ids=[Command.create({"product": "Pen", "quantity": 3, "price": 2.5})]),
]
```
- Helpers: `record()`, `ref()`, `Format(text, refs)` (a text with references in it), `Command`, `call(model, method, *args)` (or `call(ref("…"), method, *args, as_user=ref("…"))` on one record, as a user), `delete(ext_id)`, `menu(...)`, `action(...)`. `ref()` works anywhere in the values, including inside commands. External ids are `name` (current module) or `module.name`; a module may update another module's record without taking it over, so upgrading a module also upgrades the modules that depend on it.
- Install loads every record. Upgrade skips the records of files with `NOUPDATE = True` (missing ones are recreated), rewrites the others (but never the password of a user, which would end their sessions), and deletes the module's updatable records that no data file mentions any more. `call()` and `delete()` run on install, and on upgrade unless the file is `NOUPDATE`; there, a call on a record runs only when the upgrade just made that record. Demo files load when the module is installed `--with-demo`, and again on upgrades of such a module.
- CSV files are named after their model (`security/sys.access.csv`). The `id` column holds external ids, Many2one cells hold the target's external id, x2many cells hold external ids separated by spaces or commas, and empty cells mean no value. CSV records are always updatable.
- Consecutive new records of a model are created with one `create` call (300 CSV rows: one `INSERT` for the records, one for their external ids), so CSV is the format for large tables (access rules, countries, currencies).
- `env.ref("shop.demo_order_1")` returns the record. External IDs make data upgradable and referable across modules. Errors name the file, the line (CSV) and the external id.

---

## 8. APIs

| Endpoint | Purpose |
|---|---|
| `POST /rpc/<model>/<method>` | Call any public model method with a JSON body `{"ids": [...], "args": [...], "kwargs": {...}, "context": {...}}` (all optional, validated with msgspec). Session cookie or `Authorization: Bearer <api key>`. Recordsets in results are sent as ids. |
| `POST /rpc` | Several calls that only read (`@api.readonly`), in one request and one transaction: `{"calls": [{"model", "method", "ids", "args", "kwargs", "context"}, ...]}`, at most 50. The answer lists `{"result"}` or `{"error"}` for each, so a refused call leaves the others alone; an error of the database ends the request |
| `GET/POST/PATCH/DELETE /api/v1/<model>[/<id>]` | REST CRUD; one record comes with an `ETag` that `PATCH` and `DELETE` check as `If-Match` (412 when somebody changed it since); `GET` lists take `domain` (JSON), `fields`, `limit` (80, at most 1000), `offset`, `order` and return `{"records", "count", "limit", "offset"}`; `POST` returns 201 with the created record(s), `DELETE` 204 |
| `GET /api/v1/openapi.json` | OpenAPI 3.1 document of the concrete models, built from the registry's fields (the data `sys.model.field` holds) once per registry, so it follows module installs |
| `POST /web/session/login` · `/logout` · `GET /web/session/info` | Browser sessions: login sets the `modora_session` and `modora_db` cookies (HttpOnly, SameSite=Lax, Secure over HTTPS) and returns the session info with the `csrf_token` |
| `GET /web/content/<id>` · `/web/content/<model>/<id>/<field>` · `POST /web/upload` | File downloads and multipart uploads (below) |
| `POST /web/export/pivot` | The table of a pivot, as the client shows it, as an XLSX file (audited like an export) |
| `GET /web/health` · `/web/ready` · `/web/database/list` | Without a database: the process answers; the database can be used (else 503); the databases allowed for the host (`list_db`) |
| `/websocket` · `POST /rpc/sys.bus/poll` | Bus notifications pushed to clients (§9.6); polling for clients without WebSockets |

```bash
curl -s http://localhost:8069/rpc/shop.order/search_read \
  -H "Authorization: Bearer $MODORA_API_KEY" -H "Content-Type: application/json" \
  -d '{"kwargs": {"domain": [["state","=","confirmed"]], "fields": ["name","customer_id","amount_total"], "limit": 5}}'
```
- Methods starting with `_` are never callable remotely, nor methods marked `@api.private` or attributes that are not plain methods (`api.is_public_method`). `@api.readonly` documents methods that do not write. Wrong arguments, unknown fields and malformed domains are 400 errors. A client `context` may select `allowed_company_ids` only among the user's companies.
- **Audit log.** `sys.audit` (date, event, user, login, address, model, record id, description, JSON values) is append-only for code: `_log`/`_log_many` insert events in one statement inside the transaction of the change (sudo; admins may only read). Recorded: `login`, `login_failed` (committed with the throttle's count), `logout`, `password`, `two_factor` (codes on/off, passkeys), `group` (a user's groups, a group's members and implied groups, as added/removed names), `access` (rules with old/new values, API keys), `setting` (`sys.config`, values of secret-looking keys masked), `export` (`export_data`: model, count, fields) and `delete` (`BaseModel.unlink` of models with `_audit = True`: `auth.user`, `org.company`, opt-in). Environments of the module loader carry the `module_loading` context key and are not audited. The daily `cron_audit_gc` deletes events older than `audit.retention_days` (365).
- **Account lifecycle.** `auth.token` holds single-use tokens (SHA-256 only, expiring, deleted when used) for invitations (7 days), password resets (1 hour), the second sign-in step (5 minutes), passkey challenges and OpenID Connect states (with the nonce and PKCE verifier). `auth.throttle` counts failures per key (`login:`, `addr:`, `totp:`, `reset:`) in the database, so all workers share them; a failed attempt is committed before the request fails, and a key that failed too often is locked with exponential back-off (429 + `Retry-After`). Two-factor codes are TOTP (RFC 6238, ±1 step, a used step is refused again). Passkeys (`auth.passkey`: credential id, COSE public key, signature counter) are verified in pure Python (`modora.tools.webauthn`: CBOR, authenticator data, ES256/RS256 with `modora.tools.signatures`), so no native dependency is needed; attestation statements are not checked. OpenID Connect uses the authorization code flow with PKCE and a nonce, discovery and JWKS cached per process, ID tokens checked for signature (ES256/RS256), issuer, audience, expiry; `auth.oidc_identity` links a provider's subject to a user. API keys carry a `scope` (`full`, `read`) and `allowed_models`, cached in the credential: the server refuses unsafe methods from read-only keys except on handlers marked `@api_scoped` (RPC, REST), which check the method (`@api.readonly` or a read method) and the model themselves.
- **Authentication.** API keys need no CSRF token. Cookie-authenticated requests with an unsafe method send `X-CSRF-Token` (or a `csrf_token` form field); JSON routes also refuse bodies that are not `application/json`, which cross-site forms cannot send.
- **Controllers.** `@route(path, type="json"|"http", auth="user"|"bearer"|"public"|"none", methods=[...], csrf=True)` on methods of `modora.http.Controller` subclasses defined in an addon; they serve the databases where the addon is installed. Paths use Starlette syntax (`/x/{id:int}`); fixed paths match first, then paths with parameters in order of definition, except catch-all `{x:path}` paths, which match last (longest fixed prefix first). Handlers receive path, query and body (JSON object keys, or form fields) parameters that their signature accepts, and reach `request.env`, `request.json`, `request.session`, `request.set_cookie()` through the `request` proxy (a context variable). A module extends a controller by subclassing it: an override without `@route` keeps the route, `@route(...)` on an override changes the options it names. Subclasses from several modules are composed per database like models, so `super()` runs through every extension.
- **Client methods.** Every model has `fields_get`, `get_views` (generated default architectures, JSON `{"tag", "attrs", "children"}` trees, until stored views arrive in P6.3), `read_spec(spec)` and `search_read_spec(spec, domain, offset, limit, order, count_limit)` (nested reads in one query per relation, and one for all Many2one fields that show only a name: `{"customer_id": {"fields": {"display_name": {}}}, "line_ids": {"fields": {...}, "limit": 40, "order": "..."}}`; a binary field as `{"size": true}` reads the size of its content in bytes, or null, without the content), `save(values, spec)` (create or write, then read back), `name_search`, `name_create` (a record from a typed name: `[id, display_name]`) and `read_group_spec` (groups with Many2one labels and the domain of each group), next to the core `onchange` and `read_group`.
- **Fast path.** `search_read` over RPC and REST lists whose fields are all plain stored columns (no `groups`/`private` restriction for the user, no x2many, binary or non-stored computed field, and no module overriding `search_read`/`search_fetch`/`search`/`read`) are answered by one query that **returns the JSON from the DB** (`json_group_array` / `json_agg`, ordered by `row_number()`), passed through untouched. The output parses to exactly the regular result (§12: about 3× faster on SQLite 3.54 and PostgreSQL 18 for 10k rows). Floats must round-trip exactly, and databases differ: SQLite before 3.51 writes JSON floats with 15 significant digits, and SQLite builds without an extended `long double` (Windows) convert magnitudes outside [1e-80, 1e115] inexactly. The first fast read of a registry probes the database with awkward values and picks the native form, `printf('%!.17g')` text, or `printf` with a range check in the same query that sends reads holding such extreme values to the regular path (both about 2× on SQLite 3.46, where `printf` and re-parsing each float cost more); if none is exact, reads with float fields always take the regular path.
- **Files.** Downloads check access to the attachment and, unless it is `public`, read access to the record (and field) it belongs to; then the file is streamed after the commit (Range requests supported), from the folder, from the bucket through the server, or, with `file_downloads = signed`, by a redirect to an address of the bucket that works for 60 seconds. Uploads to a bucket happen outside the transaction (§3.1), after the access checks. The checksum is the `ETag` (`If-None-Match` → 304); HTML, SVG and XML are always sent as downloads, with `nosniff`. URL attachments redirect to `http(s)` addresses only. Uploads stream each file into the file store while hashing it (no full copy in memory), guess the type from the name and content rather than trusting the client, and need write access to the record they attach to.

## 9. Platform services

### 9.1 Jobs and cron
```python
orders.with_delay(priority=10, eta=timedelta(minutes=5)).action_send_confirmation()
```
- **Queueing.** `records.with_delay(priority=, eta=, queue=, max_retries=, description=)` returns a proxy; calling a method on it stores a `sys.job` row and returns it: `uuid, name, state, queue, priority, eta, model, method, record_ids, args, kwargs, context, user_id, company_id, retry, max_retries, exc_info, result, date_started, date_done, worker, cron_id`. Arguments are JSON values; recordsets are stored as `{"__records__": model, "ids": [...]}` and come back as recordsets. The JSON values of the context and the current company are kept, and the job runs as the user who queued it. A transaction that queued jobs sends `NOTIFY sys_job` when it commits (PostgreSQL).
- **States.** `pending` → `started` → `done`; a failure goes back to `pending` with `eta` 10 s, 20 s, 40 s … (at most an hour) later, or, after `max_retries` failures, to `failed`, the dead-letter state, with the traceback in `exc_info`. `UserError`s are deterministic and fail at once; `modora.jobs.RetryableJobError(seconds=…)` asks for a retry at a chosen time. `requeue()` and `cancel()` are the RPC actions; Settings › Technical › Jobs lists them.
- **Workers** (`modora jobs -d acme --concurrency 4 [--queue q] [--once]`, or `modora run --job-workers N`, threads of the serving process). A worker claims the next due job with `UPDATE sys_job SET state = 'started' WHERE id = (SELECT id … WHERE state = 'pending' AND eta <= now ORDER BY priority, eta, id LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING id` and commits; it then runs the call in a new transaction and marks the job `done` in that same transaction, so the job's effects and its state commit together. Serialization failures and lock timeouts run the job again at once (5 times, random backoff), as for HTTP requests. A worker that serves holds an advisory lock on its name on its `LISTEN` connection (PostgreSQL). Every 15 s each worker looks whose lock is free although jobs of theirs are `started`; those of a worker found gone twice, 10 s apart, are queued again. TCP keepalives of that connection make the server notice a machine that vanished. Jobs of workers without a lock (SQLite, `--once`) are queued again once they are `started` longer than `--timeout` (an hour) ago. On PostgreSQL the workers wake on `NOTIFY sys_job`; on SQLite they poll every second, and job transactions use `BEGIN IMMEDIATE` (`registry.cursor(immediate=True)`), so a job that reads then writes waits for the single writer instead of failing.
- **Many databases** (P25.3). `databases_with_jobs(config)` lists them: the configured one, those in `modora_host`, those matching a `dbfilter` that was set (never the default, which would run the jobs of every copy on the server); `-d` serves one. The runner's own thread, the dispatcher, holds one connection per database (`Listener`: `LISTEN`, the advisory lock, and a small query for when the next job or cron is due, for which no registry is loaded) and waits on all of them at once. Worker threads take turns of `TURN` (5 s) or one longer job; next is the database with the fewest running jobs, then the one served longest ago, and the last free thread only takes a database with none running. After a turn the pooled connections are closed. A registry is dropped when only scheduled actions ran, `db_idle` minutes after other work, or when `LOADED` (16) others are loaded: freed memory is too scattered to go back to the system, so what counts is how much is loaded at a time. HTTP workers unload what nobody asked for in `db_idle` minutes and has no live connection (`Server.unload_idle`), except the one used last. Measured by `tools/bench/bench_jobs_databases.py`.
- **Resting crons** (P25.3). A method may say when it is next needed (`@api.needed("_method")` returns a moment or `None`); until then, an hour at most, its cron queues nothing and the database can stay unloaded. What makes it needed sooner calls `env["sys.cron"]._wake(model, method)`. Used by reminders, time rules, the IMAP mailbox and the sharing out of deals.
- **`sys.cron`**: `name, model, method, args, interval_number, interval_type (minutes … months), nextcall, lastcall, user_id, priority, queue, max_retries, active`. On each wake the dispatcher thread of every worker process queues one `sys.job` (queue `cron`) per due cron and moves `nextcall` to the first run after now, skipping missed ones; moving it is a compare-and-set on its old value, so one process queues each run. Crons call a method (private ones too: they are set by administrators); they never evaluate stored code. `run_now()` queues a run at once. `base` schedules the clean-up of bus messages (hourly), expired sessions, finished jobs (after 7 days), unreferenced file-store files (daily) and old wizard records (hourly).
- **Tests.** `modora.tests.run_jobs(env, now=None, crons=False)` runs the due jobs that a test's transaction sees, each in a savepoint, as a worker would.

### 9.2 Reports
```python
from modora import models, report

class ShopOrder(models.Model):
    _name = "shop.order"
    ...                                          # fields, methods and views (§4.1, §6.2)

    @report(id="report_order", name="Order", filename=lambda o: f"Order-{o.name}.pdf")
    def report_order(self):
        return report.document(
            report.header(report.company_logo(), report.address(self.env.company)),
            report.for_each(self, lambda o: report.page(
                report.title(o.name),
                report.table(o.line_ids, cols=["product", "quantity", "price", "subtotal"]),
                report.totals(o, ["amount_total"]),
            )),
        )
```
The component tree renders to **Typst → PDF** (default) or **HTML** (preview and email).

- **Components** (`report.…`: `from modora import report` is both the decorator and the components' namespace; `from modora import report as r` with `@r.report` works too): `document` (pages; `header` and `footer` repeat on each, `page_number()`), `page` (starts a new page), `for_each(records, fn)`, `title`, `heading`, `text`, `field(record, name, label=)`, `fields(record, names)` (label/value pairs), `table(records, cols, headers=)` (numbers aligned right), `totals(record, names)`, `columns`, `image(bytes)` (PNG, JPEG, GIF, SVG), `company_logo()`, `address(record)` (the address fields the record has), `spacer`, `separator`. Values are formatted for the user's language and time zone by `modora.tools.formatting` (Babel/CLDR: `format_number`, `format_amount`, `format_date`, `format_datetime`, `format_field`), which mail templates use too.
- **Safety.** Record values never become markup: they are Typst string literals (`"…"` with escapes) and HTML-escaped text. The PDF is compiled in a temporary folder holding only the source and the report's images (Typst's `root`), so a report cannot read other files.
- **Definitions.** `@report(id, name, filename)` on a method of a model class of an addon (`_name` or `_inherit`), like `@view`: the model is the class's, the method runs on the records to print and is never callable over RPC. Installing the addon stores a `sys.action` of type `report` (`report` = `<module>.<id>`, also its external id). A later module extends a report by overriding its method with `super()`, or replaces it by declaring the same full external id (`@report(id="shop.report_order", …)`). `sys.action.load_reports(model)` lists a model's reports for the form's *Print* menu; a button may return `{"type": "report", "report": …, "res_ids": […]}`.
- **Printing.** `GET /report/<pdf|html>/<module.id>/<id,id…>` (`?download=1` to save) renders as the user, so record rules apply (no read access: 403); `sys.action._render_report(ids, format)` returns `(content, filename, mimetype)` for server code (mail attachments). HTML reports are served with a `Content-Security-Policy` that allows only inline styles and embedded images.

### 9.3 Mail
```python
class ShopOrder(models.Model):
    _name = "shop.order"
    _inherit = ["mail.thread"]            # messages, followers, activities; ui.chatter() in forms

order.message_post("Shipped today")                       # emailed to the followers, by a job
order.message_post("Call before delivery", message_type="note")   # internal
order.message_post_with_template("shop.mail_order_confirmed")     # template + PDF report
order.activity_schedule("Check payment", "2026-12-01")
```
- **Threads.** Whoever can read a record can read its thread (`message_fetch`: messages, followers, activities in one call) and post on it; messages, followers and activities are stored as superuser after that check, and go with the record. Files posted with a message (`attachment_ids`) become files of the record when the user uploaded them for it (`sys.attachment._attach_to`), so its readers can open them; another user's upload that is linked to nothing is refused. `files_add` adds files without a message (write access). `file_delete` and `message_delete` take back what the user added or wrote (administrators: anybody's): a deleted message keeps its place (`deleted_date`) and loses its text, files and inbox items. Emails (`mail.message._emailed`), their files (refused in `sys.attachment.unlink` too) and tracked changes stay. Message bodies are sanitized on the way in (`modora.tools.html.sanitize_html`: an allow-list of formatting tags; no scripts, styles, frames, event attributes or `javascript:` links; images only from `https` or inline data), so the chatter shows them as HTML. Each change is announced on the bus channel `mail.thread:<model>:<id>`, which readers of the record may follow (`sys.bus._check_channels`), and the chatter refreshes itself.
- **Tracking.** `tracking=True` (stored scalar and Many2one fields) makes `write` keep each record's value before its first write since the last flush (`Transaction.tracking`, read in one batch); when a flush has written everything, `flush_all` hands the pending changes to `model._track_changes(changes)`, which does nothing in `BaseModel` and, in `mail.thread`, creates one `notification` message per changed record and one `mail.message.change` row per changed field (two `create` calls for the whole batch). Change rows keep typed values in `old_/new_char`, `_integer`, `_float`, `_datetime` (a Many2one: id and display name at the time) with `res_model`, `res_id` and `field_name`, so history is a query; field and selection labels are resolved when read, in the reader's language, and fields the reader may not read are left out of `message_fetch`.
- **Activity kinds and cadences.** `mail.activity.kind` (category `email`/`call`/`meeting`/`todo`, icon, default summary, delay in days or business hours, `next_kind_id` to suggest) gives `activity_schedule(kind=…)` its summary and due date; business hours count in the company's working schedule (§5.6). A `mail.cadence` (model, domain as text evaluated like access rules) has ordered `mail.cadence.step`s (kind, summary, delay, assignee rule: who started the cadence, a user field of the record, or a given user). `records.cadence_start(cadence)` plans the first step on the matching records not yet in it with one `create`; the activities carry `cadence_id`, `cadence_step_id` and `cadence_starter_id`, so a record's place in a cadence is its open cadence activity and needs no other table. `action_done` works in batch: one `notification` per record (`_message_log_many`, one `create`), then per step the records still matching get the next step's activities and the others leave (logged); the hourly `mail.cadence._cron_check` stops records that left their domain meanwhile, and `cadence_stop()` ends it on demand. Starting, each step and stopping run the same queries for 10 or 1,000 records.
- **Inbox.** `mail.inbox` holds one item per user and event (kind `mention`, `assignment`, `message` on a followed record, `activity` due; summary, sanitized excerpt, record and its client address from `sys.action._record_paths`). `mail.inbox._notify(items)` is the single entry point: it drops the author's own items, keeps one item per user and message (mention before assignment before message), creates them in one `create` and pushes each user's unread count on `user:<id>` with one grouped count. Mentions are ids sent with the message (`message_post(mention_ids=…)`), kept only for users who can read the record; followers are found through `auth.user.contact_id`; tracked `auth.user` Many2one changes and activity assignment add `assignment` items, and an hourly cron adds `activity` items on the due date (`due_notified`). `auth.user.notify_by` (`inbox`, `email`, `digest`, self-writeable) marks items `pending` for email: one job per batch for `email` (skipping followers already emailed the message itself), and one daily digest per user (`digest_date`). The client's bell opens a panel with two tabs: Inbox (these items; a new unread one also arrives as a banner) and Activities (`mail.activity.load_mine`: the user's activities soonest first with the record's name and address, names only of records the user may read; counted per model as late, today and planned, each model opening its list, then the due ones with Done and Tomorrow, `action_tomorrow`, whose toast can undo).
- **What is next.** Models with a thread have `activity_state` (`overdue`, `today`, `planned`), `activity_date` and `activity_user_ids`: computed in one query, and searched as a subquery on the activities (`RecordsOf(model, node, column)` in `modora.orm.domains`), so lists filter by them at any size. `activity_board` feeds the activity view: one query finds the page of records (those due first on top) among the records the user may read, the rest read that page. Creating, moving and finishing activities announces `mail.activity/changed` on `user:<uid>` of the users concerned; finishing one marks its notices in the inbox read. Contacts have a thread.
- **Incoming email.** `mail.route._receive(raw)` is the one entry point, fed by the IMAP cron (`_cron_fetch`: unseen emails in batches of 50, each in a savepoint, marked `\Seen` after commit through `cr.postcommit`) and by `POST /mail/inbound` (`auth="public"`, HMAC-SHA256 of the body with `mail.inbound_secret`). An email whose `Message-ID` is already stored is skipped, so retries and re-reads are harmless. Delivery reports (`multipart/report; report-type=delivery-status`, or a `mailer-daemon`/`postmaster` sender) mark the original message `failed` and the failed addresses' contacts `email_bounced`. Replies are matched by the `Message-ID`s in `In-Reply-To`/`References` (outgoing and incoming messages keep theirs in `mail.message.message_id`), then by the reply-to address outgoing emails carry, `reply+<model>-<id>-<sig>@<mail.inbound_domain>`, where `sig` is an HMAC of model and id with a per-database key (`mail.secret`), so a forged address names no thread. `mail.thread._message_receive(msg)` posts it as an `email` message (sender in `email_from`, author the user with that address if any, attachments). An email to a `mail.route` address (exact, or local part on any domain) creates a record through the overridable `_message_new(msg, route)` as the route's owner, and its sender follows it. Each email costs the same queries.
- **Followers** are `contact.contact` records. A `comment` goes by email to the followers with an address (except the author) and to explicit `recipient_ids`; a `note` never leaves; activities marked done log a `notification`.
- **Templates.** `mail.template` subjects, bodies (HTML, auto-escaped) and addresses are **minijinja** templates with `object`, `user`, `ctx` and `format_date`, `format_datetime`, `format_amount`, `format_number`. Records are passed as read-only proxies exposing field values (never methods or private fields) as the rendering user, and a fuel limit stops runaway loops. `recipient_field` names the contacts to email, `report` a report attached as PDF.
- **Sending.** A message with recipients is `outgoing` and queues `mail.message._send()` on the `mail` job queue. Its email has a text and an HTML part and the attachments. Each is sent outside the transaction (§3.1) and its state committed at once, so a job that runs again sends none twice. Failures are retried by the job queue; the last attempt (`job_final_attempt` in the job's context) marks the message `failed` with the error, and `retry_send()` queues it again. The transport is set per database in `sys.config`: `mail.transport` (`smtp`, `file`: `.eml` files under `<data_dir>/mail/<database>/`, or `none`), `mail.smtp_host`, `mail.smtp_port`, `mail.smtp_encryption` (`none`, `starttls`, `ssl`), `mail.smtp_user`, `mail.smtp_password`, `mail.default_from`. Tests receive email with `modora.tests.smtp.SmtpSink`.

### 9.3.1 Agenda
The built-in `agenda` addon (P13.10), shown to users as **Calendar** (the code keeps `agenda`, since `calendar` is a view type), builds on `mail`; the two standards it speaks are framework tools without a database: `modora.tools.rrule` (recurrence rules, RFC 5545, on local datetimes) and `modora.tools.ics` (reading and writing iCalendar, with `VTIMEZONE`s made from `zoneinfo`).

- **Events.** `agenda.event` has a start and an end in UTC, the time zone its hours are meant in, an organizer (`user_id`), attendees and optionally the record it is about (`res_model`, `res_id`). Whole days are stored as midnights that no time zone moves; `until` is the exclusive end, stored for range queries. Private events are readable by their organizer and attendees only; `free_busy(contact_ids, start, stop)` tells when anybody is busy, never with what, in one query.
- **Repeated events are rows.** Each occurrence is an `agenda.event`, so the calendar, search, access rules, free/busy and records linked to one meeting need nothing special. `agenda.series` holds the rule and makes them a year ahead; a daily cron goes on from there. `origin` is the local time the rule gave an occurrence, which stays its identity (`RECURRENCE-ID`) when it is moved. The rule runs on local time, so 9:00 stays 9:00 when the clocks change. A write applies to one event unless `apply_to` is `following` or `all`; a new time or rule for several events ends the series there and starts another.
- **Invitations.** `action_invite` sends a `METHOD:REQUEST` calendar part (and the same as an attachment) to attendees not told yet of the version they should know (`sent_sequence` < `sequence`); one email covers a whole series. The `ORGANIZER` is the signed reply address of the event (§9.3), so the answer a mail client sends reaches `_message_receive` like any reply. An answer counts only from the attendee's own address and for the event's present time: `time_sequence` is the version that last changed it, and a new time asks everybody again. Cancelling, or taking an attendee off, sends `METHOD:CANCEL`. Users answer from their inbox or with the form's buttons.
- **Activities.** An activity of the kind category `meeting` makes an event of an hour at the first free hour of its user that day. The day of one is the day of the other; an activity given up takes its event with it unless people were invited.
- **Reminders** (P23.6). `remind` says how long before (10 minutes unless chosen otherwise; whole days have none). `remind_at` is stored and empty once people were reminded of the present time (`reminded_for`), so a job each minute finds what is due with one indexed query and a new time is another reminder. The organizer and the attendees who are users and did not decline get an inbox item of kind `reminder`, which their devices show too.
- **Feeds.** `GET /agenda/feed/<secret>.ics` is a user's calendar for other programs: read with that user's rights, stored as a digest, replaced by asking for a new address.
- **Internal writes.** Fields only the module sets (`uid`, `sequence`, `series_id`, `origin`, an activity's `event_id`) are dropped from the calls of users, and the context flag of the module's own writes counts for the superuser only: a call cannot reach another user's events through a series.

### 9.4 i18n
```python
from modora import _, _for, _lt

raise UserError(_("Order %s has no lines.", order.name))     # in the caller's env.lang
STATES = {"draft": _lt("Draft")}                                # translated when shown
subject = _for(user.lang, "Your invitation")                    # what somebody else will read
name = fields.Char(translate=True)                              # one text per language
```
- **Source language.** Code, views and data are written in English, `en_US` (`modora.tools.i18n.SOURCE_LANG`). Each addon may ship `i18n/<lang>.po` (`fr.po` for every French variant, refined by `fr_CA.po`), read with Babel and cached until the file changes.
- **Code strings.** `_(source, *args, **kwargs)` translates with the catalog of the caller's addon (from its module name) into the language of the caller's `self.env` (else of the HTTP request), then applies `%` arguments or `{name}` keywords. `_lt(source)` is a lazy `str` translated when shown, for module-level constants. `_for(lang, source, …)` is for emails, inbox items and notifications: they are in the language of who reads them, not of who causes them. The messages of constraints (`message="…"`) are translated when they are raised. The security log and what the model reads stay in English.
- **Interface strings.** Field labels, help texts and selection labels (`fields_get`) and the `string`, `help`, `placeholder` and `confirm` attributes of views are translated when the client reads them, with the merged catalogs of the modules installed in the database (later modules win); the combined-view cache is already per language.
- **Translated fields.** `translate=True` (Char, Text, Html) stores `{"en_US": …, "fr_FR": …}` in a JSON column (`jsonb` on PostgreSQL). Records read the text of `env.lang`, else the source; `write` changes the text of `env.lang` only (and the source when it has none), a dict sets every language; `create` in another language sets that text as the source too. Domains and `ORDER BY` use `COALESCE(col->>lang, col->>'en_US')` (`JSON_EXTRACT` on SQLite), so searches and sorting follow the language. Making an existing text field translated converts its values to `{"en_US": text}` at schema sync. `sys.menu.name` and `sys.action.name` are translated; translated fields are left out of the DB-built JSON fast path (§8).
- **Data translations.** At install and upgrade, and when a language is activated, the `.po` translations of a module's records are copied into their translated fields for the active languages, matched by their source text. The names of countries and currencies are not in `.po` files: `locale` takes them from Unicode CLDR for each active language (`_own_translations`), and leaves names given by hand.
- **The client** (P25.6). `@modora/i18n` has `t("Save")`, `plural(count, "1 record", "{count} records")` and `rich("Open {screen}.", {…})`; the first argument is always a plain string, so the texts are read out of the code. They are in the `.po` of the addon whose code has them (`web` for the client itself; places start with `client/`), and `GET /web/translations/<lang>` serves those of all installed addons (public, `ETag`, about 21 KB for Arabic). The page loads them before the rest of the client runs, so constants may use `t()` too; another language is another page load.
- **Shipped languages.** Arabic (`ar.po`) comes with every built-in addon. CI fails when a text cannot be translated (`frontend/tools/texts.mjs` finds texts outside `t()`) or has no Arabic (`modora i18n check --lang ar`): whoever adds a text adds its translation, or asks for one in the pull request.
- **Commands.** `modora i18n export <module> --lang fr [-o file]` writes every term of the module (code strings found with `ast`, view attributes, the labels of the fields it adds, the translated values of its records) with its locations, keeping translations already in the file; `modora i18n import <module> --lang fr_FR [--file po]` loads a file into the module's records; `modora i18n check --lang fr [modules]` lists what is not translated and exits with 1 when there is anything.

### 9.5 CLI
```
modora shell   -d sqlite:///modora.db                       # default DB when -d is omitted
modora run     -d postgresql://u:p@localhost/acme --workers 4 -i shop -u contact --dev reload
modora module  install|upgrade|uninstall|list shop -d acme
modora db      init|dump|load|drop|duplicate acme [--with-demo]
modora host    add|remove|list acme.example.com acme [--main]
modora jobs    -d acme --concurrency 4 [--queue mail] [--once]
modora test    -d sqlite:///test.db --tags /shop
modora i18n    export|import|check shop --lang fr
modora scaffold library ./addons --model library.book [--title Library] [--license MIT]
```
```python
$ modora shell -d sqlite:///modora.db
>>> env["shop.order"].search_count([("state", "=", "draft")])
3
>>> env.ref("shop.demo_order_1").action_confirm()
True
>>> env.cr.commit()
```
Config precedence: CLI > `MODORA_*` env vars > `modora.conf` (INI) > defaults.

- `-d` (and the database argument of `db` commands) is a URL or a **name** resolved against the configured URL: `acme` is `sqlite:///<folder of the configured file>/acme.db`, or the database `acme` on the configured PostgreSQL server.
- `run` serves the `-d` database and the databases next to it (same folder or server) that match `dbfilter`, with Granian (`--workers`, `--host`, `--port`) or `--server uvicorn`; `--dev reload` restarts on code changes (Uvicorn), `--dev debug` adds tracebacks to error responses. `-i`/`-u` install or upgrade modules first (creating and initializing the database if needed, with `MODORA_ADMIN_PASSWORD` as the admin password, else a random one it prints). Workers receive the resolved configuration through `MODORA_SERVER_CONFIG`.
- `db init` creates the database if needed and installs `base` plus `-i` modules, and sets the admin password (`--admin-password`, else a random one it prints); `db drop` drops the database and its file store; `db duplicate` copies both (the copy gets a new `database.uuid`). Destructive commands (`db drop`, `module uninstall`) ask for confirmation unless given `--yes`.
- `db dump` writes a **portable zip archive**: a manifest (format, dialect, modules and versions), one JSON-lines file per table (column names, then one array per row) and the file-store files the attachments refer to. `db load` composes the registry of the dumped modules, creates the schema from it and inserts the rows, so an archive loads into either database kind (SQLite ⇄ PostgreSQL); the modules' code must be available.
- `scaffold` writes a new addon (§5.3) into the folder given (default `addons`) from the templates in `modora/cli/templates/addon`: `pyproject.toml` (entry point, hatchling build of the folder as `modora/addons/<name>/`, ruff settings), `__manifest__.py`, `models/<model>.py` with fields, a stored computed field, a constraint, two actions and list, form and search views, `security/sys.access.csv`, `data/menus.py` (window action and menus), `tests/test_<model>.py` (`TransactionCase`, including a query-count contract) and a README. It refuses a name that is not a Python identifier, an existing folder and the name of an installed addon. The generated module installs and its tests pass as written.
- `shell` binds `env` (superuser), `registry`, `Command`, `fields`, `models`, `api` and `sql`; it uses IPython or ptpython when installed (`--interface`), else the standard console, and runs standard input as a script when it is not a terminal. Nothing is committed unless the session calls `env.cr.commit()`.

### 9.6 Bus
```python
env["sys.bus"]._send(f"user:{user.id}", "notification", {"title": "Export ready"})
```
- **Sending.** `sys.bus._send(channel, type, payload)` (and `_send_many`) queues the message on the transaction; a pre-commit hook inserts all of a transaction's messages in one `INSERT` and, on PostgreSQL, notifies `sys_bus` in the same statement, so the notification is delivered when the transaction commits and a rollback sends nothing. Rows older than an hour are deleted by `sys.bus._gc()`.
- **Delivering.** Each server process keeps one `BusHub` per database (`modora.bus`) with a thread while it has subscribers. The thread waits on a `modora.db.listen.Listener` (`LISTEN sys_bus` on a connection of its own on PostgreSQL, with a 10 s safety poll; a 0.5 s poll on SQLite), reads the rows committed since its last read and calls each subscriber whose channels match. Ids are taken just before commit, so a row can appear after one with a higher id: every read also looks at the last 5 seconds of rows and skips ids it already delivered.
- **`/websocket`.** The database is chosen as for HTTP requests. Browsers authenticate with the session cookie, and then the `Origin` must be the server's own host (so another site cannot open a connection with the user's cookie); programs send `Authorization: Bearer <api key>`. Frames are JSON: the client sends `{"subscribe": [channels], "last": id}` (it replaces the followed channels; the session is checked again each time) and receives `{"event": "subscribed", "channels", "last"}`, then `{"event": "messages", "messages": [{"id", "channel", "type", "payload"}]}`. With `last`, the messages after that id still in the table come first, so a reconnecting client misses nothing; without it the connection starts from now. Close codes: 4401 not authenticated, 4403 forbidden, 4404 no database, 4400 malformed frame. Granian serves WebSockets itself; Uvicorn uses `wsproto`.
- **Presence and revocation.** A client may also send `{"presence": "online" | "away", "looking": bool}` about its user (§9.9). A connection that is refused is opened and then closed, since browsers tell a page no close code of one that never opened: it would try again for ever. `sys.bus._revoke(user_ids, channel)` takes a channel away from open connections when the transaction commits; what was sent before still arrives.
- **Channels** are strings. A user may follow `user:<own id>`, `company:<id>` of their companies, `broadcast`, and `records:<model>` and `record:<model>:<id>` of what they may read; modules allow more by overriding `sys.bus._check_channels(channels)`. `POST /rpc/sys.bus/poll` with `args: [channels, last]` returns the same messages for clients that poll (without `last`, polling starts from now).
- **Client.** `bus.subscribe(channel, handler)` in `@modora/core` opens the connection on first use, resubscribes when channels change and reconnects with growing delays, asking for what it missed by the last id it saw.
  `bus.batch(change)` sends several changes of channels at once, `bus.onReturn(handler)` tells when a lost connection is back and `bus.say(presence)` keeps saying who is here.
- **Working together** (P13.9). A transaction that creates, writes or deletes records of a stored model that is not plumbing (`registry.followed`: no `sys.*`) sends one message per model on `records:<model>`: up to 200 ids, the user and the page that did it (`X-Modora-Client`). Lists, boards and forms showing the model reload (`useFollowRecords`), not for their own changes and not while the page is hidden. The first change shows within a second; while others keep changing records the pause between two reloads doubles, from 3 seconds to 15 when a record on the screen changed and to 60 for other records of the model, and it is short again after a quiet time (P20.6: with a fixed pause the reloads of all pages grow with the square of the number of people). Pages with a form open tell each other on `record:<model>:<id>` (`open`, said in the message with which the live connection follows the record, answered with `here`, and `closed`; `sys.bus.announce`), so nothing is stored and a page that vanished is forgotten.
- **Two saves of one record.** `read_spec` returns `__version` (when, to the microsecond, and by whom the record was last written, in the same query) when asked, and `save(values, spec, version)` locks the row and raises `ConflictError` (409) when it moved on, with the values the record has now. The form compares them with what it was opened with: nothing it shows changed, it saves; else it lists the other user's changes and lets the user save theirs over them (only the fields they edited), take the newer version or go on editing.

### 9.7 Import and export
- **Columns** are field paths: `name`, `customer_id/country_id/code` (relations show display names, several joined with `, `; selections show labels), `id` (external id), `.id` (database id), `customer_id/id` and `customer_id/.id` (a relation by external id or id).
- **Export.** `records.export_data(paths)` returns rows (batch reads through the prefetch); `POST /web/export/<csv|xlsx>` with `{model, fields, headers, ids | domain}` sends a file: UTF-8 CSV with a byte-order mark, or XLSX written by **xlsxwriter** with typed cells (numbers, booleans, dates), a bold frozen header and fitted columns. The list view's *Export* dialog picks the fields (its columns at first) and the format and exports the records the list shows.
- **Import.** `model.load(fields, rows, options)` (`modora.orm.data_exchange`) is batch first: each relational column is resolved in one query (by name through `_rec_name`, by external id or by id; an ambiguous or unknown name is an error), new records are created with one `create` call, rows whose `id`/`.id` names an existing record update it, and new external ids are stored under the `__import__` module. Cells are converted per field type (numbers with `decimal_separator`/`thousands_separator`, yes/no words, ISO dates or `date_format`, selection keys or labels, x2many names separated by commas). It is all or nothing: any error writes nothing, and every error is returned with its row number and field.
- **Wizard.** `sys.import` (a transient model) holds the uploaded file. `preview(options)` reads it (CSV with the separator sniffed and UTF-8 or Windows-1252 text, or XLSX/XLS/ODS through **python-calamine**) and returns the header, the first 10 rows, the row count, the importable fields and a suggested field for each column (matched by field name or label). `execute(fields, options, dry_run)` imports, or with `dry_run` imports in a savepoint that is rolled back. The list view's *Import* dialog uploads the file, shows the preview with one field selector per column, then *Test* and *Import*.

### 9.8 AI assistant (Ora)
The built-in `ai` addon (PLAN P12) adds **Ora**, an assistant present on every screen once the addon is installed and a provider is configured.

- **Same rights as the user.** Ora is a client, not a privileged component. Each tool call runs in an environment of the signed-in user (uid, allowed companies, the conversation's context) and reaches only what RPC reaches: public methods (`api.is_public_method`), never `_` methods, never `sudo()`. Its rights are therefore exactly the user's API rights, checked by the same `sys.access` rows, record rules and field `groups` (§4.9); there is no second permission system. Public methods that elevate with `sudo()` are part of this boundary: each checks the caller's rights first, and an access-matrix snapshot test (every model × group) keeps the rules reviewed.
- **Approval for side effects.** Reads run at once. Creating, writing and deleting records, calling methods marked `@api.tool(confirm=True)`, sending mail and outbound calls come back as pending actions that show the exact changes and run only after the user approves. What Ora reads (emails, documents, records written by others) is untrusted: it can at most lead to actions this user could take, and nothing leaves the system without approval. The system prompt names the assistant, the user, their company and today's date (in the user's time zone), so it stays the same all day and can be cached.
- **Providers.** `modora.ai` (framework, no addon) defines normalised messages (text, images, documents, tool calls and results), tools as JSON Schema, streaming events, structured output and usage, and three wire protocols written on `httpx2` (the maintained successor of `httpx`) rather than vendor SDKs: Anthropic Messages, OpenAI Chat Completions (also, with a base URL, every OpenAI-compatible server, local models included) and Gemini `generateContent`. Models carry capability flags (tool use, images, PDF input, structured output, prompt caching); the layer falls back when one is missing (images and PDFs become text, the output schema and the tools are described in the system prompt and parsed from the answer) and marks the system prompt and tools cacheable where the provider supports it. Reasoning blocks a provider returns are replayed to the same protocol only. Rate limits, overload and server errors are retried with back-off or after `Retry-After`; `modora.ai.FakeProvider` answers from a script (also as JSON, for the browser tests). `ai.provider` (per company; the API key write-only and private, or read from a `MODORA_AI_*` server environment variable) and `ai.llm` (a catalogue kept as data: model id, context window, prices, capabilities; *Load models* adds the chat models a provider lists, through `Provider.models()`) configure it, with a default model per purpose (`agent`, `fast`, chosen in Settings). Code calls a model through `ai.llm._complete`, which checks the budgets and records the call as an `ai.run`; the built client is kept per process while the provider's configuration is unchanged.
- **Agent loop.** A turn is a job (§9.1) in the user's environment (`modora.addons.ai.agent`). The worker's transaction is committed before the turn starts and the model is called with no database transaction open; every step (load the conversation, run a tool, store an answer, push streamed text) is a short transaction of its own, run again when it conflicts with another one, like a request (the model is not asked again), and each tool call runs as the user through RPC's entry point (`call_method`); the answer streams to the browser over the bus (§9.6). A tool marked `confirm` becomes a pending `ai.action` that stops the turn; once the user has decided every action of the turn, a new job runs the approved ones and continues. Turn jobs are not retried (a failure is recorded on the run). Limits per turn (tool calls, time) and budgets per user and company (tokens or cost per day and month) are checked before each call. `ai.chat` and `ai.chat.message` hold conversations (visible to their owner only, administrators included; a removed user's chats go with them and personal-data erasure scrubs the others), `ai.run` one turn's model, tokens, cost and tool calls (kept without the user once the user is removed, so company budgets still count them); changes made through Ora are audited (`sys.audit`, `via: ai`).
- **Tools.** A small generic set rather than one tool per method: describe models and fields (filtered by access, with their `help` texts, so good help texts make Ora better), `search_read_spec`, `read_group_spec`, `name_search`, read a record, create/write/unlink, open an action or record in the client, read an attachment, and call methods that addons mark `@api.tool` (schema from type hints and the docstring through msgspec). **What the screens offer** is reached through `list_actions`, `open_action`, `run_action` and `submit_dialog` (`modora.addons.ai.actions`): `offers()` reads the user's own form and list (buttons whose `invisible` holds for a record are left out, evaluated by the reference evaluator; `@api.batch_action` with its groups and access; server actions with their groups) plus the methods marked `@api.tool(listed=True)`, and nothing else runs, so a new button is within Ora's reach without a new tool and the tool set stays small (26 tools, about 2,800 tokens). Methods marked `@api.readonly` run at once, so a dialog costs one approval: the filled-in form, with names instead of ids. More tools read messages, print, export, import (tried and taken back before it is proposed), open screens and, for administrators, read and change settings without their secrets. `OWN_HANDS` names what stays with the user: deciding Ora's own proposals, credentials, and scripts. Tools marked `personal` (they act on the user's screen or may show what only they see) are not offered where others read the answer. A test compares every method the client calls and every button of every view with what Ora is offered, so a feature it cannot reach fails the build. Documents go natively to models that accept PDFs and images, otherwise as extracted text cached by checksum. `private` fields, fields of `groups=` the user is not in and fields marked `ai=False` are refused in every tool (fields, domains, orders, groupings, aggregates, written values and dotted paths), so they are never sent to a provider; each company chooses the models of the catalogue Ora may use (`ai.llm.company_ids`). Every tool requires read access to its model and goes through RPC's `call_method`. File and image values are base64 text or `{"attachment_id": id}` (a file the user may read, attached to a record or the chat); images under 16×16 pixels are refused as made-up placeholders, the proposal describes files (`PNG image, 640x480 px, 52.1 kB`) instead of printing their bytes, and the panel's card shows the images a change sets.
- **Surfaces.** The client panel (the current action, record or selection as context, reported by views through `screen` in `@modora/core` and read on the server with the user's rights and shown as the context line above the question; streamed answers ending in a caret; confirm cards; views of the models an approved change touched reload; opened from the orb in the top bar (still, turning while Ora works) or Ctrl/⌘+J; a column beside the stage from 1,240 px, which makes room for it so it never covers the field a card talks about, over the stage below that, and a sheet from the bottom on phones; styles: `ora.css` of `@modora/ui`), `@Ora` in any chatter (answered in the thread by the bot user `ai.user_ora`, whose display name each database may change), an `ai` action in automation rules (classify, extract into fields with validated JSON output, summarise; in batches of records per model call, as the action's *run as* user and within the budgets; answers checked by `modora.ai.schema` before one `write` per distinct value set), `records.ai_extract(schema, sources)` for code, and **`/mcp`**, an MCP server (Streamable HTTP, stateless: one JSON-RPC message per `POST`, JSON answers, no stream) that offers the same tools to external agents with an API key whose user may use the assistant, its scope applied (§8): read-only keys see and run only tools whose `reads_only` holds, model-limited keys only their models; tools are annotated `readOnlyHint`/`destructiveHint`, changes run at once (the client asks its user) and are audited; foreign `Origin` headers are refused.
- **Building without code.** Administrators can ask Ora for custom fields, automation rules and saved searches: data, never code, each confirmed and audited. Code addons are written outside the running server, by developers or coding agents, with `modora scaffold`, `modora introspect` (models, fields, views and methods as JSON) and `modora test`, and installed the normal way; a running server never loads generated code.
- **Tests.** A scripted fake provider drives the loop in unit and Playwright tests; protocol tests replay recorded HTTP exchanges; an eval suite of business tasks on the `shop` demo data (`tools/ai_evals.py`; its own workflow, nightly, outside the main CI) scores each configured provider. A task passes when exact checks of the database and the answer hold (no model judges another); each carries a reference solution, so the CI proves without a model that the tools can do every task and that the checks tell a right result from none.

---

### 9.9 Discuss (team chat)
The built-in `discuss` addon: rooms, direct chats and chats about records, live.

- **Rooms.** `discuss.room` is `open` (anyone in its company and groups finds and joins it), `private` (by invitation) or `direct` (one per set of people: a unique key of the sorted user ids, so two people opening it at once get the same one). `discuss.member` holds a person's role (`owner`, `member`), what they read last (`last_read_id`) and their choices (`notify`: all, mentions, none; `muted`; `pinned`). Only members read a room, administrators included; owners change it, set roles and remove people, and when no owner is left any member may.
- **Access.** Clients never write these models: every change is a public method of `discuss.room` or `discuss.message` that checks membership and then works as superuser, and the models' `sys.access` rows give members reading only (so lists, search and Ora see one's own rooms). `_post(...)` posts from server code, as a member or not.
- **Order and read state.** Posting takes the room's turn first (`cr.take_turns`: an advisory lock until the transaction ends), so the messages of a room commit in the order of their ids and "read up to this id" never skips one. The room's own row is not written: under repeatable read, two people posting at once would fail on it instead of waiting. Nothing is stored per member and message: unread is counted from `last_read_id` with an index on `(room_id, id)` and stops at 100. Posting takes the same few statements for 2 or 5,000 members; `overview()` gives all of a user's rooms, their counts and last messages in one round.
- **Delivery.** A room has the bus channel `discuss.room:<id>`, which only members may follow: `discuss.message/new` and `/changed` carry the whole message, `discuss.room/typing`, `/members`, `/changed` and `/closed` the rest; what concerns one person (joined, left, read elsewhere, choices) goes to `user:<id>`. The client keeps rooms and pages in its query cache and patches them from the bus; back after a lost connection it asks again for what it shows. Someone removed loses the channel at once (`sys.bus._revoke`), not at the next subscription.
- **Text.** A message is kept as typed (`text`: searched, edited) and as HTML made from it (`body`: everything escaped, then links, mentions and light marks such as `**bold**`; no HTML is taken from clients). Links to records of the database become `discuss.reference` rows, shown as cards read with the *reader's* rights; a reader without them sees that there is a record, not which. The server never fetches a link, so there are no previews of outside pages.
- **Mentions** make an inbox item (§9.3; an email for those who chose it) also in a muted room; `@all` leaves out who muted it. Reading the room settles them.
- **Files** of a message open over the conversation (`FileViewer`, `FileLinks` and `MessageFiles` of `@modora/ui`, which the history of a record uses too): pictures, films, sound, PDF where the browser draws it, and plain text, shown as text (CSV as a table, its first 1,000 rows). Pictures and texts get larger with the wheel (over a text with Ctrl), two fingers, buttons and keys, at the point the pointer is over (`zoom.ts`); a large picture is dragged. The composers of Discuss and of the chatter send files as they are chosen (`useUploads` in `@modora/core`). What a browser would run (HTML, SVG) and all else is downloaded.
- **Presence.** An open page says `{"presence": "online" \| "away"}` on its bus connection. Each server process writes the users of its connections to `sys.presence` every 15 seconds in one statement and tells only the changes on the channel `presence`; whoever was not written for 40 seconds is offline, so a closed browser (or a killed process) shows within a minute. Whether somebody has a page in front of them (`looking`: visible, with the focus, touched in the last five minutes) is kept apart: it ends within a second or two of turning to another window, hiding or closing the page, tells nobody, and decides when their devices hear of news (§10.4).
- **Search** is the words of `_search_fields` (trigram index on PostgreSQL) in the rooms one is in, newest first.
- **Keeping and erasing.** Settings give each kind of room a number of days; a daily job deletes older messages in batches, pinned ones stay. A deleted message keeps its row without text and files. Erasing a contact removes their names and addresses from messages, and the export of personal data lists what they wrote (`_export_references`, a hook of every model beside `_erase_references`).
- **Answers for several readers.** The context key `access_audience` (`env.audience`: user ids) narrows every access check, record rule and field group to what the user *and each of them* may do. It only takes rights away, so any caller may send it.
- **Ora in rooms** (`discuss_ai`). `@Ora` in a message starts a turn of the asker (their budget and model) with the room's active members as audience, only tools that read, and the last 30 messages of the room, read when the model is asked and never copied. The answer is a message of Ora's in the room. Above 200 members Ora gets no tool but `read_room`. `read_room` reads the user's rooms, for an audience only those that all of it is in; it serves "summarise what I missed", asked in the user's own chat with Ora.
- **In the client** the app is a screen (`registry.screens`, §10) and a panel over any other page, in the place of Ora's (`side.ts`: one of them at a time). *Discuss* on a form (`registry.formTools`) lists what was said about the record in one's rooms and posts its card in the one chosen.
- **Targets**, checked by the `pgdiscuss` suite of `tools/bench` in CI with 1,000,000 messages in 200 rooms and 5,000 people in one of them: overview 150 ms, a page of messages 40 ms, any search 50 ms, a presence beat of 5,000 people 1 s, 100 messages a second, a fourth of them into the room of 5,000. The targets hold on the development server (docs/benchmarks.md); CI fails at three times a target, since times do not carry over between machines.

### 9.10 Calls (P23)
Sound, pictures and a shared screen between the people of a room, directly between their browsers (WebRTC). The server says who is in a call and carries the few messages with which two browsers find each other; it never sees sound or pictures, so there is no media server.

- **Who.** Only members of a room see, start, join or end its call: the public methods are `discuss.room.join_call` and those of `discuss.call` (`stay`, `leave`, `decline`, `ring`, `share`, `signal`, `network`), and the models' `sys.access` rows let members read only. A room has **one live call** (a partial unique index on `room_id`): when two people call each other at once, the second transaction meets the index, is run again like any conflict and joins the first one's call.
- **States.** A call is `ringing`, `open`, `ended` or `missed` (nobody came); a person in it `ringing`, `joined`, `left`, `declined` or `missed`. Every change of people also writes the call (`version`), so two at the same moment run one after the other, and pages drop news older than what they have. A call ends when one person is left in it, except one that *waits*.
- **Ringing or waiting.** In a direct chat of up to four people the others ring for 45 seconds. In rooms and larger chats, and for meetings, nobody's devices ring: the call `waits`, also with one person in it, and the others see it and join. Whoever is in a call can ring other members.
- **At most four people** (`LIMIT`). Everybody sends their sound and picture to every other person, so the work of each device grows with the number of people; the next one is told that the call is full. Measured with test pictures on a server without a graphics card, encoding took about a third of a processor core with one other person at 960 pixels, 80% with two at 640 and a third with three at 320, the size a tile of four has on a phone; a fifth person would mean a fourth stream of sound and pictures up from each phone, for tiles that are smaller still.
- **Signalling.** The state of a call goes to the room's channel (`discuss.call/changed`: the whole call). What browsers tell each other holds **network addresses**, which are personal data: `signal` puts it on the channel `discuss.call:<user>:<key>` of one page, whose key the page made up, and which only this user may follow. These rows of `sys.bus` are emptied when the person leaves and when the call ends, and once more by the job that looks after the call (the rows themselves go with the bus's own clean-up: the number of a message must not be used twice).
- **Seats.** Each page that joins gets the next `seat`. Of two pages the one with the higher seat makes the offer, so offers never cross; signals name both seats, and those for a page that left are dropped. The same user joining on another device takes the call over there.
- **Silence.** A page says every 15 seconds that it is there (`stay`); one not heard of for 45 seconds is out. A job looks once a minute, so a call whose browsers all crashed ends too.
- **Network.** Settings take the addresses of STUN and TURN servers, none by default: no outside service is told of anybody's address unless an administrator says so. With a shared secret each page gets a name and password for the relay that end after six hours (HMAC-SHA1 of `<end>:<user id>`, the scheme TURN servers know as a REST API or `use-auth-secret`), else the fixed ones of a rented relay. *Always through the relay* hides the addresses of the people from each other. Settings test the relay from the browser: *missing*, *refuses the password*, *cannot be reached* or *works*.
- **In the client** (`apps/web/src/discuss/call/`) the call lives in a store outside the router (`engine.ts`), so changing screens does not touch it. `peer.ts` is one connection to one person, with one place each for sound, camera and screen that exist from the start: turning the camera on or sharing swaps what is sent, without a new negotiation. A connection that breaks is tried again on the same sockets, then with new ones, for as long as both are in the call. `quality.ts` decides from the loss and delay each second: the picture gets smaller, then slower, then stops, before anything is taken from the sound, and a weak connection shows as such.
- **Screens** are sent sharp rather than smooth (`contentHint: "text"`, full resolution at few pictures a second) by one person at a time (`share`), who sees a bar that says so.
- **Afterwards** the room has a line with the length of the call, or that it was missed; who did not answer has an inbox item of kind `call`. Muted rooms, quiet hours and the choice of notifications (§10.4) hold for ringing too.
- **Contacts and meetings.** The form of a contact who is another user has *Call*. `discuss_agenda` (installed by itself with `discuss` and `agenda`) adds *Call in Modora* to events: attendees who are users meet in their direct chat, from *Join the call* or from the reminder (§9.3.1).

## 10. Frontend

```
frontend/  (pnpm workspace → built into modora/addons/web/static/dist)
├── packages/expr     evaluator of the JSON expression trees (§6.5), tested with the shared vectors
├── packages/core     RPC client, session, registries, menus and actions, view descriptions
├── packages/fields   widget registry and the built-in widgets: char, text, integer, float, monetary,
│                     boolean, date, datetime, selection, json, many2one, one2many (inline list),
│                     many2many (tags), statusbar, badge, binary, image, html, priority, handle
├── packages/views    interpreters: list · form · search · kanban · pivot · graph · calendar · activity · dashboard, and window actions
├── packages/charts   the charts (SVG on d3-scale and d3-shape), loaded with the first one shown
├── packages/ui       the component library: tokens, glass material, wallpaper, components (§10.1)
└── apps/web          the SPA shell (login, menus, routing), shared entries, @modora/web
```
- **Stack.** React 19, TypeScript, Vite; TanStack Query (requests and caching), Router (the URL holds the state, see *Addresses*), Table and Virtual (list rows); Radix UI popovers and menus. Source packages are imported as TypeScript by the app, so only `apps/web` has a build.
- **Addresses.** `/web` is the home screen; `/web/<action>[/<id>|/new]…` lists the actions opened in turn, each followed by the record open in its form: `/web/contacts`, `/web/contacts/42`, `/web/contacts/new`, `/web/contacts/42/contact-tags/7` (tag 7, opened from contact 42). An action is named by its `path` (`sys.action.path`: lowercase letters, digits, `-` and `_`, unique, set with `action(..., path=...)` in data files) or `action-<id>`; an external id works when typed. The view type of the last action, when not its first, is `?view=list`. An action that follows a record is loaded with that record as `active_id`: its `domain` and `context` may be expression texts using it (`"[('customer_id', '=', active_id)]"`, evaluated by `sys.action.load_action(ref, active_id)` with `modora.tools.expr`, and checked when the action is saved), which is how a form's related-record buttons open the records of the form's record, also after a reload. Earlier steps become breadcrumbs, so a reload or a shared link restores the whole trail; the sidebar follows the first action's menu. The `web` addon serves the page at every `/web/...` address except those starting with a reserved segment (`static`, `content`, `session`, `database`, `upload`, `health`, `new`), which action paths cannot use.
- **Screen memory.** Each action in the address is a *screen* with an id, kept as `trail` (one id per action) in the browser's history entry; an entry opened by its address takes ids from the entry's own key (`trail.tsx` of the shell). Moving within the trail (a record, its breadcrumbs, another view) hands on the ids of the actions that stay, opening a menu makes a new one. `screenMemory(id)` of `@modora/core` keeps named JSON values per screen in the tab's `sessionStorage` (the 50 used last, for the signed-in user of the database, dropped at log-out), and views read and write them with `useKept(name, initial)`, a `useState` that the screen keeps, and `useKeptScroll`. Kept are the search's facets, the list's sorting, page, open groups and scrolled place, the board's place, the view type and the records of the form's pager. So the back button, a breadcrumb and a reload find a list as it was left, and a menu opens it afresh. Dialogs give `ScreenMemoryContext` the value `null` and keep nothing. A page number belongs to the records searched: another search starts at its first page.
- **Shell.** The home screen (`/web`) shows the root menus as app tiles. An app's icon (`sys.menu.icon`) is an SVG file of its addon's static folder, given as `<addon>/<path>` (`contact/icons/app.svg`, served at `/web/static/contact/icons/app.svg`), drawn in white as a CSS mask on a gradient of the app's own colour, so every icon fits both themes; other values show as text (a letter); the apps button of the top bar returns to it from anywhere. Beside the tiles, addons may put panels: components added to `registry.homePanels` (rendered in key order, usually with the library's `HomePanel`); a panel that renders nothing takes no room, and with none the tiles take the whole width. An open app shows its menu tree in a left sidebar (sections fold; collapsible on wide screens). The frame (`shell.css` of `@modora/ui`): a top bar of glass capsules (the apps button and the one trail of where the user is: the app, then the breadcrumbs of the open actions and record; the search of the page in the middle, its tint without the blur, on a row of its own up to 860 px and hidden on forms; the company switcher, the menu search, Ora, the sun or moon that turns the theme, the bell and the user's face), the glass sidebar and the paper stage the views sit on; the page itself never scrolls, the stage and the sidebar do. Views fill the top bar through `ShellSlotsContext` of `@modora/core` (portals into the trail and the search place; without a shell they render in place). A new screen (another action, or a form after its list, not the next record) rises into the stage (scale and lift, 450 ms, none with reduced motion). Up to 860 px wide the sidebar gives way to a bottom bar with the app's first menus and a "Menu" button that opens the whole tree as a drawer (Escape closes it). Ora's panel is a glass column on the right: from 1240 px the stage moves aside to make room (and stays centred in what is left); below, the panel lies over the stage, as a sheet on phones. The user menu is a popover with the user's name, the theme (system, light, dark) and the glass (clear, tinted) as segmented controls, the profile and logging out; the profile (name, email, language, timezone, theme, password) writes through `auth.user.update_preferences` (only the fields in `SELF_WRITEABLE`, also for users who may not write users) and `change_password`. The theme (`auth.user.theme`: `system`, `light`, `dark`) is sent in the session info and set as `data-theme` on `<html>`; colours are CSS custom properties (`--md-*`) with a light and a dark set, and the last theme is remembered on the device so the login page and the first paint use it.
- **Company switcher** (hidden while the user may use one company only): a popover, on phones a sheet from the user's. Branches (`parent_id`) stand below their company in a lighter shade of its colour, each with its logo or initials; a check mark tells the current company, an eye those shown too. One click shows the current company, its group or all; a click on a company makes it the current one, and keeps the others when it was among those shown. *Choose companies…* ticks any other choice and applies it at once: the page reloads once per choice.
- **Screens of an addon.** An action of type `client` opens the component registered for its `tag` (`registry.screens.add("discuss", Screen)`) with `{action, id, query, onOpen}`: the number after the action in the address, the address's query and a way to change the number. `registry.formTools` adds buttons to the bar of every saved record's form (`{model, id, label}`). Things beside the page (Ora, the chat) share one place: `sidePanel(name, close)` and `takeSide(name)`.
- **Palette.** `Ctrl+K` (`⌘K`), or the magnifier in the top bar, opens the `CommandPalette` of `@modora/ui` over any screen. It searches the menu tree already loaded (`sys.menu.load_menus`, so only menus the user may see), by every word of the menu's name and of the names above it, without regard to case and accents, the best-fitting name first; Enter opens the menu afresh, with Ctrl in a new tab. Escape closes it, and on touch screens a cross. The home screen has no search of its own: this one finds the apps too. The text editor keeps its own `Ctrl+K` (a link). Below the menus come what `sys.search.find` answers while the user types: window actions no menu shows, and records of the models with `_search_fields` (§4.6), one group per model, with the value that matched. An empty palette starts with the records opened last: the browser keeps only where they are, and `sys.search.names` gives their names, so what was deleted or is no longer the user's is left out. With the `ai` addon the last row asks Ora what was typed, in a new chat.
- **Client calls.** `call(model, method, {ids, args, kwargs, context})` posts to `/rpc/<model>/<method>` with the session's CSRF token and context. With `together: true`, the reads a page makes at one moment (a record and its messages, the tiles of a dashboard, what a page load asks for) share requests, five calls at most in each: signing in, the transaction and what several of them read are then paid for once (P20.7). Menus come from `sys.menu.load_menus()` (the tree the user may see, with the `action_path` of each menu's action), actions from `sys.action.load_action(ref)` (an id, `action-<id>`, an external id or a path), views from `get_views` (one call per action for its view types plus `form` and `search`).
- **Views.** The list reads pages with `search_read_spec` (sortable columns, a pager whose range can be typed, `1-500` showing 500 records at once and 10,000 at most, selection with a floating bar of glass for its actions, totals of `sum`/`avg` columns, groups from `read_group_spec` expanded on click, rows reordered by a `handle` column; rows are virtualized and measured, and on phones each row is a card: the first column bold, the filled ones below it). The search is a capsule of facets in the top bar with a panel of filters, group-bys and favourites; the stage's toolbar holds the view's buttons, the list's pager and the view switcher (a segmented control of icons); the styles of the control panel and the list are `views.css` of `@modora/ui`. The form reads its record with `read_spec`, calls `onchange` for defaults and when a field marked `on_change` by `fields_get` changes (a field other fields' computes or `@onchange` methods depend on), and saves only the changed fields with `save`, x2many rows as commands. The header's buttons float in a glass bar above it with the Print menu (the model's reports) and Delete, its status field in a second bar and the pager in a third (the record's place among those of the list or board page it was opened from; unsaved changes are saved before it moves on); a button saves the record, runs its call and reads the record again, one at a time: until the call has ended it shows a spinner and no button of the form takes a click (`useRunning` in `running.ts`, also used by the buttons of cards); the sheet starts with the title and the related-record buttons (`ui.stat_buttons` of `ui.stat_button` nodes: icon, `count` field, label; other modules add theirs by inheriting the view), the notebook is the library's `Tabs`, a save bar floats at the bottom while there are unsaved changes, and the chatter sits beside the sheet from 1,360 px (styles: `form.css` of `@modora/ui`). The kanban view groups cards in columns (by `default_group_by` or the search's first grouping); when the grouping is a Many2one or selection field a card moves to another column by mouse (drag), by touch (press and hold for 350 ms, then drag, so a swipe still scrolls) and by keyboard (Space lifts it, the arrow keys choose the column, Space or Enter drops, Escape cancels, each step announced): the lifted card follows the pointer, its place is held, the target column is marked, and the drop writes the field (styles: `views.css`). The chatter's message, note and activity buttons are a `ToggleBar` (words always shown below the sheet and on screens without hover, 44 px high); team notes are violet with a lock and "Team only"; the activity composer picks the kind with icon toggles (`mail.activity.kind.icon`), the due date with the `DatePicker` and the user with the Many2one widget, and edits an existing activity the same way (styles: `chatter.css`). The search view builds facets from its fields (`filter_domain` with `self`), filters (OR inside a group, groups separated by `separator` and AND-ed) and group-bys; an action's context may name the ones active at start: `{"search_defaults": ["installed"]}`. Users add their own: a *custom filter* is a list of rules (a field that `fields_get` marks `searchable`, a condition for its type, a value), all or any of which must hold, turned into a domain on the client (`custom-filter.tsx`; days of a datetime are the user's days) and changed by clicking its facet; a *custom group* is any `groupable` field, dates as `<field>:<year|quarter|month|week|day>` of `read_group`. Saving a favourite stores the resulting domain and groupings, and the search becomes that favourite. The records load once the search view has said what is searched, so a list never loads unfiltered first. The kanban view groups cards in columns (`default_group_by` or the search's group-by) and moves a card to another Many2one or selection column by drag and drop. Expressions are evaluated on normalized values (§6.5).
- **Analysis views.** The pivot and the graph read groups with `read_group_spec`, one call per question, as aggregates that add up (an average is asked as a sum and a count), so totals never need a query of their own. A pivot is a list of *loads*: the first reads the first level of both axes, opening a header adds one that reads the level below it as finely as the other axis shows, and *Expand all* replaces them by one; folding, sorting and measures already read ask nothing. More than 20,000 groups are refused with a message, not cut short. The groupings of the search take the place of the view's rows (or of the graph's groups). A graph has at most eight series or pieces, the rest gathered as "Other"; periods without records are drawn; its numbers show as a table too. Clicking a number or mark opens the records behind it in the action's list, as one more facet of the search that can be taken away (the list opens even if the action does not offer it). The charts of `packages/charts` know no models, take their colours from the tokens (`--md-chart-1…8`, a fixed order checked for colour blindness on both surfaces) and work with the keyboard, reading out the mark in question.
- **Calendar.** One `search_read_spec` reads the records that touch the days shown (2,000 at most, with a note when there are more); another month or week is another read. `calendar-data.ts` keeps where a record stands as days and minutes in the user's time, so hours stay put when clocks change. Records that take whole days (date fields, or datetimes whose `all_day` field is set) are stored as their first and last day at midnight UTC and are the same days in every time zone. A move or a new length is one `write` of the date fields; the record stands where it was dropped until the read after it, and goes back with the reason when refused. A click or drag on free room makes a record: a small card asks for its name (`rec_name` of `get_views`: the `_rec_name` field when it is a stored, writable text), *More options* and `quick_create=False` open the form with the dates as `default_…` context. Colours follow the value (a record's id, a selection's place), never its rank. The filters above the calendar hide records already read.
- **Activities.** The activity view shows records by kind of activity; a cell tells when the next one is due and opens a panel to finish it (with a word on how it went, logged on the record), change it or plan another with the chatter's composer (`ActivityComposer`). The bell counts unread notices plus the activities due today or late (a notice about an activity still to do counts once); a model in its Activities tab opens that model's activity view, or its list, on the user's own.
- **Dashboards.** `ui.dashboard` holds `kpi` and `tile` nodes, each about the view's model or the `model` it names (`get_views` describes those models too, and leaves out the tiles of models or fields the user may not read). Each tile asks one question that is one query, all at the same time over their own connections: a number is `aggregate_spec` (the running period and the same stretch of the one before in one pass, `FILTER (WHERE …)`), a graph or pivot `read_group_spec`, a short list `search_read_spec` with `count_limit=0`. The periods are the user's days (`dashboard-data.ts`). A click opens the records behind a number as a facet of a list, of the tile's `action` or of the dashboard's own model. Sums of a period over large tables want an index that holds the date, the fields of the domain and the measure, so PostgreSQL reads nothing else (`shop.order`: `(date, state, amount_total)`). Such a scan costs about 0.4 µs per row, so the periods of the tiles, not the size of the table, decide the time: the eight tiles of the shop take 75–100 ms together over 1M orders. An app whose first menu opens a dashboard has it as its home.
- **List tools** (P13.6). A row of an `editable` list is a small form (`useFormRecord` with the values the list has, so opening it asks for nothing): it runs `onchange` and is saved with one `save` when it is left. A field set on the selection is one `write` with all the ids, and a method marked `@api.batch_action` one call; `get_views` lists those the user may run as `batch_actions` of the model when a list is asked for. How a user arranged the client (columns shown, columns of a board folded) is kept in `sys.user_setting`, read once per page load (`useUserSetting`), as differences from the view, so what an upgrade adds still shows.
- **Lines** (P19.3). The lines of a record belong to its form: they are rows of the field's value (`Row`), marked `new`, `changed` or `removed` with the names of the fields that changed, and sent as commands when the record is saved, in its one call. `LinesField` shows them. A list with `editable` edits them in place, with a button on the row for the form when the model has one; without it a click opens the line. The form of a line (`LineDialog`, a page of its own on phones) runs on `useLineRecord`: it reads the fields the list does not have, lays the unsaved changes over them, asks `onchange` with the unsaved record as `parent`, and gives the row back; closing it leaves the row as it was. Lines of a line nest the same way. The views named by `mode` share the rows (P19.4): `RecordTable` shows a list and `RecordCards` a board, with the same handles (mouse, touch, keyboard), and a switch between them is kept per user and field (`useUserSetting`, `lines.<model>.<field>`). On phones the board shows, or the columns of the list as cards, and lines are edited in their form only. `readSpec` reads what all the views of `mode` need, so switching asks for nothing. Of many lines (P19.5) the record's read brings the first 80 (`limit` of the list), the ids of the rest (`"rest": true` in the specification) and the `totals` of its `sum` and `avg` columns over all of them, in the same two queries however many there are; the value then holds rows and bare ids. Another page is read when it shows, beside the value, since looking is not a change. Only marked rows are sent: the server lays the commands over the lines it has, so `onchange` and compute methods see every line, and `onchange(…, totals=…)` answers the totals with what is not saved. Moving a line writes the ones between its old and new place, which take each other's numbers; the handle's `max` total gives a new line its place after lines that were not read. A line's buttons work once it is saved, and its record is read again after them. An edit in place asks the line's `onchange` too, then the record's, so computed fields follow before anything is saved; a save waits for what is on its way.
- **One question at a time.** What a change brings with it (`onchange`) depends on what the changes before it brought, so a record, and each of its lines, asks about one change after the other (`Turns`): asked side by side, a slow answer would undo a later one. A question that still waits when the same field changes again is not asked, a save waits for all of them, and an answer never replaces what was entered after its change.
- **Boards** (P13.7). A board is one request, `read_board` (P20.6): the groups of `read_group_spec` by the column's field and by the `progress` field when there is one, with the counts and the `sum` (the client adds the parts up), and the first cards of every column that is not folded, in one query for all of them. A column that shows all it has, which the counts say, is read without a `LIMIT` (P20.7): with one, PostgreSQL goes through the column in its order until it has enough, past every old deal of a closed stage. Each column reads further pages of its own, without counting them again.
- **Rights in the client.** Views show what the user may do (`access` of `get_views`, §6.3). A form whose record the user may not write shows every field read-only, without the save bar, *Delete* or the default-value menus, also in a dialog; where a record rule decides, the form asks `record_access` with the record, and again after a save. A new record the user may not create is refused when the form opens. Lists and boards leave out *New*, *Import*, *Delete*, the handle and the dragging of cards; a card that a record rule refuses goes back with the reason. The view attributes `create`, `edit` and `delete` (`False`) take the same away from everyone; `edit=False` is about saved records, so such a form may still create them. Buttons of a view stay, as their methods check the rights themselves; `invisible` hides one.
- **Look (§10.1, PLAN P16).** Every screen is built from one component library, `packages/ui`, whose components know nothing about models or RPC; widgets and views compose them. Widget names, `FieldProps` and the `--md-*` properties that addon styles use stay compatible.
- **Widgets.** A field node uses the widget named by its `widget` attribute, else the one named after its type; an unknown widget falls back to the type's. Every widget receives the same `FieldProps`: `name`, `value`, `field` (its `fields_get` description), `attrs`, `readonly`, `required`, `mode` (`form`, `list`, `kanban`), `record`, `onChange`, the evaluated `domain` and `context`, the `models`' fields and the field's `subviews`, and `invalid` when the form shows the value as refused. The built-in widgets are compositions of the library (§10.1): `char` and `email` a `TextInput` (a password never shows read-only), `text` and `json` a `TextArea`, `html` the `RichTextEditor` (shown sanitized), `integer`, `float` and `monetary` a `NumberInput` in the user's number format, `float_time` a `DurationInput`, `boolean` a `Switch` (a `Checkbox` in lists, or with `widget="checkbox"`), `selection` a `Select`, `badge` a `StatusPill`, `priority` `Stars`, `statusbar` `StatusSteps`, `date` and `datetime` the `DatePicker` (the user's time zone), `binary` a `FileField` (name from the field that `filename=` names, size from the read) and `image` an `ImageField` (initials when empty). `many2one` and `many2many_tags` use the `Combobox` and `TagInput` (one `name_search` when the list opens and one per pause in typing; extra rows create the typed name with `name_create`, create and edit it, or search more), and `one2many` the `RecordTable` (lines moved with a `handle` column by pointer or keyboard, renumbering only the lines that change). Opening a record, editing one in a dialog and searching in a dialog are services the views give the widgets through a React context (`useRecordServices` of `@modora/fields`, provided by the action view): the fields package knows no views, and a widget without the services leaves those choices out. `display_name` is searchable through `_rec_name`, so such a search can carry the typed text. They send the same values as before: dates as `YYYY-MM-DD`, datetimes in UTC, an emptied number as 0, an emptied text as false; a file only when it is replaced (base64) or removed (false).

Addon widgets ship as prebuilt ES modules. React and `@modora/web` are externals resolved through an **import map**:
```ts
// addons/shop/static/src/stock_badge.tsx → built to static/dist/shop.js
import { registry, type FieldProps } from "@modora/web";
function StockBadge({ record, name }: FieldProps) { /* … */ }
registry.fields.add("stock_badge", StockBadge);
```
The page's import map points `react`, `react/jsx-runtime`, `react-dom` and `@modora/web` at stable entry files of the client's own build (`/web/static/web/dist/react.js` …), which re-export the chunks the app itself uses, so an addon module shares the app's React and registries. The server sends each installed addon's `static/dist/*.js` entry in the session info (`assets`), and the client loads them with `import()` before the first view; views using a widget registered later re-render. Production needs no Node and no per-request asset bundling.

**Shipping and testing.** `pnpm build` writes the bundle into `modora/addons/web/static/dist`, which git ignores; the `modora` wheel and sdist include it (a hatch build artifact), so `pip install modora` then `modora run` serves the client with no Node installed. Node is a build tool only and never a runtime dependency.

**Building from a checkout.** `uv sync` installs Node.js for the OS from the `nodejs-wheel-binaries` package (the `web` dependency group, prebuilt wheels for Linux x86-64/arm64, macOS and Windows x64; never compiled from source), so a fresh clone needs no system Node or pnpm. `modora.cli.webclient` (standard library only) builds the client with `pnpm install --frozen-lockfile` and `pnpm build`, using pnpm and node on `PATH` if both are there, otherwise that Node.js running the pnpm version that `frontend/package.json` names through its `npx`, otherwise `npx` on `PATH`. The client counts as out of date when a source file under `frontend/` (its top-level manifests, `apps/` and `packages/`, not `node_modules` or tests) is newer than `dist/index.html`. Three entry points use it:

* `modora run` in a source checkout (a `frontend/` next to the package) builds the client first when it is missing or out of date. A failure only warns, and the server starts anyway; `--build` always builds and fails on error, `--no-build` skips the check. Installed packages have no `frontend/` and skip this step;
* `modora web build [--force]` runs the same build on demand;
* the wheel and sdist build hook (`packages/modora/hatch_build.py`, which loads `webclient.py` by path) builds the client when it is missing or out of date, and fails the build if there is no bundle and nothing to build it with. A wheel built from the sdist uses the bundle the sdist carries. Editable installs (`uv sync`) skip the hook.

CI builds the client once (types, unit tests, build), checks that the wheel built with it serves `/web` from a clean environment without Node, and runs the Playwright end-to-end tests (`frontend/e2e`: contacts, the example addon widget, the shell, import/export, and the shop's order → confirm → PDF → email flow with a job worker) against a real server on SQLite and on PostgreSQL.

The `web` addon (auto-installed with `base`) serves `GET /web` (the page), `GET /web/static/<addon>/<path>` (files of an installed addon's `static/` folder: hashed `assets/` files cached for a year, others revalidated; a file with a precompressed copy beside it, `<name>.br` or `<name>.gz`, is sent as the copy the browser's `Accept-Encoding` allows, Brotli first, with `Vary: Accept-Encoding`; the client build writes both copies of its scripts, stylesheets, SVG and JSON files, so nothing is compressed per request) and redirects `/` to `/web`; these routes need no database, so the login page loads before one is chosen.

### 10.1 Look: tokens and material

The look of every screen comes from one place, `packages/ui` (`@modora/ui`): its design tokens, the glass material, the wallpaper and the components. The gallery (`pnpm dev`, `gallery.html`) shows every component in every state.

- **Tokens** (`src/styles/tokens.css`) are CSS custom properties named `--md-*`: colour roles (text: `text`, `muted`, `subtle`, `primary-strong`, `danger`, `success`, `warning`, `note-text`, `on-primary`; surfaces: `paper`, `surface`, `surface-2`, `fill`, `hover`, `accent`, `danger-bg`, `success-bg`, `warning-bg`, `note-bg`; accents: `primary`, `primary-fill`, `line`, `badge`, `presence`), radii (`radius-xs` … `radius-2xl`, `radius-full`), spacing in 4 px steps (`space-1` … `space-12`), the touch target (`target`, 44 px), the type scale (`text-xs` 13 px … `text-display`), weights, shadows (`shadow-sm` … `shadow-lg`, `raised`), easing curves (`ease`, `ease-out`, `ease-in`, `ease-spring`, `ease-settle`) and durations. Every colour is one `light-dark(<light>, <dark>)` declaration: `color-scheme` on the root picks the side, so `data-theme="light"`/`"dark"` on `<html>` forces a theme and no attribute follows the device. The names of the first client (`--md-bg`, `--md-surface`, `--md-text`, `--md-muted`, `--md-primary`, `--md-border`, `--md-radius`, …) stay defined, so addon stylesheets keep working.
- **Contrast.** Text on every surface has a contrast of at least 4.5:1 in both themes. `packages/ui/test/contrast.test.ts` reads the tokens and checks each text colour on each surface it can sit on; a surface with transparency (paper, washes, glass) is blended over every backdrop below it first, the wallpaper's colours included, with clear glass, tinted glass and reduced transparency.
- **Glass** (`.md-glass`, in `src/styles/material.css`) is a translucent tint (`--md-glass-tint`), a blur with more saturation, a soft shadow and a rim of light drawn as a 1.4 px gradient ring. It is for floating layers only: the top bar, the sidebar, bars that float over the content, menus, popovers, panels and dialogs (`.md-glass-float`, a denser tint for layers that hold text). Long text and table rows sit on paper (`.md-paper`, nearly opaque), never on glass. In Chromium the rounded edge of a glass layer also bends the backdrop, like the rim of a lens: `watchRefraction` gives the layer an SVG filter (blur, a displacement map computed once per size and radius, saturation) as its `backdrop-filter`; other browsers keep the plain blur. With `prefers-reduced-transparency` the glass is solid and unblurred.
- **Clear or tinted.** Users choose between clear glass and tinted glass (calmer, less of the wallpaper shows) next to the theme: `auth.user.glass` (`clear`, `tinted`), in `SELF_WRITEABLE` and the session info, set as `data-glass` on `<html>`.
- **Wallpaper.** An inline SVG (`Wallpaper`) behind everything: a coast under the sky, drawn only with the `--md-sky-*`, `--md-hill-*`, `--md-sea-*`, `--md-dune-*` and `--md-sun` tokens, so it follows the theme; stars and the moon's craters show by night (`data-night` on `<html>`, set whichever way the theme was chosen).
- **Theme change.** `switchTheme` animates a change between light and dark: the sun (or moon) sinks, the new theme spreads from just below it as a growing circle with a soft edge (a view transition masked by a radial gradient whose radius is an animated `@property`), and the moon (or sun) rises. It is skipped, and the theme changes at once, when the user prefers reduced motion, when the browser has no view transitions, and on slow graphics (fewer than 24 frames per second while the sun sinks: then only the sun and moon move). The theme and the glass are remembered on the device, so the login page and the first paint use them before the session is read.
- **Font.** Inter (variable, with optical sizes; SIL Open Font License 1.1, listed in `NOTICE`) is bundled from the `@fontsource-variable/inter` package and served by the client itself: no font is loaded from another site. Each script (Latin, Cyrillic, Greek, Vietnamese) is a separate file the browser fetches only when a page uses it.
- **Components** (`src/*.tsx`, styles in `src/styles/components.css`) know nothing about models or RPC: widgets and views compose them and set no colours of their own. The base set: `GlassPanel` and `Capsule`; `Button` and `IconButton` (an icon that opens up to icon and text on hover or focus); `SegmentedControl` and `Tabs` (a choice with a sliding pill; arrow keys move it); `ToggleBar` (icon toggles that open up to icon and text, at most one pressed, the pill under it); `TextInput`, `TextArea`, `NumberInput` (the user's separators, arrow keys step, Shift steps by ten) and `DurationInput`; `RichText` and `RichTextEditor` (HTML is sanitized against an allowlist before it is shown); `Switch`, `Checkbox` and `Select`; `StatusPill`, `StatusSteps` and `Stars`; `DatePicker`, `Calendar` and `TimeList` (a grid with arrow keys, Page Up/Down by month, typed dates in the user's format); `Combobox` and `TagInput` (the ARIA combobox pattern, with extra rows such as "Create" and "Search more…"); `RecordTable` and `DragHandle` (rows moved by pointer, or lifted with Space and moved with the arrow keys, each move announced); `FileField` and `ImageField`; `Avatar`, `CountBadge`, `Tag` and `EmptyState`; `Skeleton`, `SkeletonRows`, `SkeletonCards` and `ViewSkeleton` (the shape of what loads: a list's rows under its real headers, a form's sheet, kanban cards; one sheen sweeps them, they fade in after a moment so quick loads show nothing, and they are announced once as "Loading"; no view shows a bare "Loading…" text); `StatButton`; `Field` (a label around a control, for forms outside views: sign-in, profile, dialogs); `Popover`, `Menu` (items, radio groups and check items), `Dialog` and `Sheet` (built on Radix; a dialog becomes a sheet from the bottom on phones); `ToastProvider` and `useToast` (short confirmations at the bottom, Undo where the action can be undone); `ConfirmProvider` and `useConfirm` (the client's own alert dialog in place of the browser's `confirm()`: a tinted icon, the question, what follows from it, and buttons that name the action; a destructive question starts on Cancel; an action passed with the question runs inside the dialog, which shows a failure and stays open); `Orb` (Ora's sphere, decorative); `BannerProvider` and `useBanner` (news at the top right with actions, in a polite live region; leaves by itself, waits under the pointer or focus, and moves to the bottom while the field being edited would be under it); the stroke icons (`iconFor(name)`) and the `Logo`. Composite pieces come with the screens that use them (shell, chatter, notifications, kanban, Ora; `pages.css` for messages and the pages outside views: sign-in, profile, import and export). An invalid input shows an icon and its message, never colour alone. Addon widgets import the library from `@modora/web`. **The library owns every colour:** the client app and the other packages have no stylesheet of their own beyond the gallery's, and a unit test (`packages/ui/test/colours.test.ts`) fails on any colour value or inline colour outside `packages/ui`.
- **First page.** The sign-in page and the shell load first; the views (list, form, kanban and the rest), the profile and Ora's panel are loaded when first shown (`React.lazy`), so the first page's script and stylesheet stay near their size before the glass look (about 186 kB compressed in P16.12).
- **Gallery.** `pnpm dev` serves `/web/static/web/dist/gallery.html`, every component in each of its states, in the chosen theme and glass (`?theme=dark&glass=tinted`); it is not part of the build. `pnpm gallery-test` (Playwright, run by CI) compares a screenshot of each gallery section in light and dark, opens the menu, dialog and combobox list, and checks that nothing scrolls sideways at 360 and 720 px. Keyboard behaviour is covered by unit tests (`packages/ui/test/keyboard.test.tsx`).
- **Screens.** `pnpm screens` (Playwright, run by CI) starts a server on a fresh database and opens every screen of the client (sign-in, home, kanban, list, forms, settings, profile, menus, notifications, Ora, import and export, and the phone layout) in light and dark: in Chromium it compares each with its picture in `e2e-screens/` (times and dates masked) and runs axe, which must find no serious or critical issue; in Firefox and WebKit the same screens must open without errors and without scrolling sideways. `pnpm guides` takes the pictures of the guides (`docs/_static/screens/`) from the demo data of the built-in apps; it runs before a release and compares nothing.

### 10.2 Phones
How the client is laid out on a phone (P21). The rules are in `packages/ui/src/styles/phone.css`; `frontend/e2e/phone.spec.ts` goes through every kind of screen at 360 pixels in Chromium and WebKit.

**When.** The *layout* follows the width: up to 600 px a window is a phone's, whatever the device. The *size of targets* and the gestures follow the pointer (`pointer: coarse`), so tablets and touch screens have them in the wide layout too. Nothing is taken away on a phone: what does not fit is in a menu, never missing.

**Where things are.** What is read is at the top, what is pressed is at the bottom, where a thumb reaches it.

- **Top bar**: back on a screen opened from another, else the apps; the title, with all the room that is left, cut only when it is longer than the screen; the search of everything; the user, with the number of what waits for them. The user opens a sheet with the inbox, the chat, Ora, the company, the profile, the theme and signing out: every place of the wide top bar in at most two taps.
- **Bottom bar**: the first menus of the app (up to three) and the button for all of them, which opens a sheet that ends with all apps. On a record, and while records are chosen, the actions take its place, with the button for the menus kept.
- **Sheets**: menus, filters, choices and small dialogs come up from the bottom, at most to 56 px below the top, and scroll inside. Forms opened over a page fill the screen.

| Screen | Shows first | Main action | In a sheet |
|---|---|---|---|
| Home | the apps, then what addons add | | |
| List | records as cards: the first column, the status beside it, then up to four columns that have a value | *New* (+) | view, filters and grouping, import, export, columns |
| Chosen records | the cards with their marks | the first action of the selection | the others |
| Board | one column: its records and totals; the names of all columns above it | *New* (+) in that column | on a card: open, move to |
| Record | status and place in the list on one line, related records, then the fields in one column | the form's first button; *Save*, with *Discard*, once something changed | the other buttons, duplicate, print, delete |
| Calendar | the day with its week above it, or the agenda, as the user left it | *New* (+) at that time | month and week, who is shown |
| Pivot, tables | the first column stays while the others scroll; a faded edge and a line of text say there are more | | measures, rows and columns |
| Dashboard | numbers two in a row, then charts and lists over the full width | | |
| Chat | the last messages | write and send | |

**Sizes.** A target is at least 44 × 44 px and the main action 48 px high; text in fields is 16 px, below which iOS zooms the page. The bars keep the distance the device asks for (`env(safe-area-inset-*)`). A page never scrolls sideways; a table, the names of a board's columns and pictures may, inside themselves, and show that they do.

**Typing.** The bar with *Save* stays above the keyboard and the menus give way to it. A field asks for the keyboard that fits (`inputmode`, `type`, `autocomplete`, `enterkeyhint`): decimal for numbers and amounts, telephone, email, address of a site. A field for a picture offers the camera.

**Gestures** are shortcuts. Each has a button that does the same, so nothing needs one, and a keyboard and a screen reader reach everything:

| Gesture | Does | The same without it |
|---|---|---|
| Hold a card in a list | choose it, then others by tapping | *Choose* in the menu of the list; Space on the card |
| Swipe a board or a day sideways | the next column or day | its name above; arrow keys |
| Hold and drag a card of a board | move it, also to the next column at the edge | *Move to* on the card |
| Swipe a sheet down | close it | *Close*, the page behind it, Escape, back |

A swipe that starts at the edge of the screen belongs to the browser. The browser's back closes a sheet before it leaves the page. A sheet is a dialog: it takes the focus, keeps it and gives it back; a change of column, day or number of chosen records is announced. With reduced motion, sheets and columns change without sliding.

### 10.3 An installable app
The client installs from the browser (P21.5): `manifest.webmanifest`, icons and a service worker (`apps/web/src/sw.js`).

- **What the worker keeps** is the program: the page, scripts, styles and Latin letters of one build, listed in it by `vite.config.ts` with a version made of their content. Pages of the client open from there, with or without a connection. Whatever carries records (`/rpc`, `/web/session`, `/web/content`, exports, reports) passes by it: **nothing the server says about records is stored on the device**, so offline Modora opens and says so, but shows no records. The modules of other addons come from the server first and from the last copy without a connection.
- **Its address** is `/web/sw.js`, because a worker only serves pages below it. The server fills in the reserved segments (`RESERVED_PATHS`), which the worker leaves alone. A route of an addon under `/web/…` that is opened as a page (a download) needs its first segment there; a test compares them with the routes.
- **A new release** is another version, so the browser fetches it beside the one in use. An open page asks for it every half hour, when it is looked at again, and when the live connection comes back. It moves on by itself while the page is hidden and nothing would be lost (`mayReload`: no unsaved form or text, dialog or field in use), else a bar offers *Update*, which waits while something is unsaved. Code that holds text of the user says so with `useUnsaved(active)` (`@modora/core`). The files of the release before stay until the next one, for pages still open.
- **Signing out** runs what was registered with `onSignOut`, ends the session, and drops every `modora.*` key of the browser's storage (drafts, records opened, screens), the notifications shown and the count on the icon. Only how the device looks stays (`LOOKS` in `core/src/device.ts`).
- A server that cannot be reached signs nobody out: the page says so and tries again.
- **Where it installs** (`useInstall`): Chrome and Edge on Android, Windows, macOS and Linux ask the user themselves (`beforeinstallprompt`); Safari on iOS and on a Mac has it in its own menus, so *Install the app* shows the steps. Firefox on computers has no web apps.

### 10.4 Notifications on devices
Web Push (P21.6), in `mail`: `modora/tools/webpush.py` encrypts (RFC 8291) and signs (RFC 8292) with `cryptography`, `mail.device` holds the subscriptions.

- **A device belongs to a session** (`ondelete="cascade"`): signing out, a new password or a session that ran out end it. The browser remembers who turned it on, so another user of the same browser does not inherit it. The profile lists the devices, tests and removes them.
- **Sending.** Code that has news calls `mail.device._tell(records, user_ids)`. A job calls `records._push(user_ids)`, which leaves out what was read or decided meanwhile and gives the rest to `mail.device._send`. Users who are looking at a page (`sys.presence._looking`) are told a minute later, if it still waits; all others at once, also with Modora open beside or behind another window. Users without a device cost one query in all.
- **What** a user hears of are kinds (`mail.device._push_kinds`, extended by modules): mentions, activities, direct messages and calls (`discuss`), reminders of meetings (`agenda`), approvals (`ai`). `auth.user.push_off` lists those not wanted, `push_text` how much is said: all, only who, or only that there is something. Nothing is sent in quiet hours; the inbox fills as usual. A room set to *Nothing* sends nothing.
- **Trust.** A subscription is an address given by a browser that the server will call, so only https addresses of the known push services are taken (`webpush.HOSTS`, more with the parameter `mail.push_hosts`), and redirects are not followed. The service sees where a message goes, not what it says. The worker opens pages of Modora only.
- **Turning it on.** Browsers ask only after a tap, so the installed app offers it in a bar (until *Not now*, for that sign-in), as the profile does. The first message is sent at once (`mail.device.test`): it goes the whole way, so the user sees whether it works. Each step has a time limit, and what fails in the browser is reported to the server's log.
- **Who sends** is told to the push service: `web.base_url`, else the address the first device was added at (`mail.push_address`), else an email address. Apple's refuses messages of `@localhost`.
- **Held back by the computer.** Windows and macOS can hide what a browser shows (*Do not disturb*, a Focus, notifications of the browser off) and tell the page nothing, so the profile says where to look.
- **Failures.** 404 and 410 delete the device; 429, 5xx and no answer are tried again, for that device alone, up to five times.
- The private key (`mail.push_private_key`) is made at first use and never changed: a new one ends every subscription.

### 10.5 Right to left
Arabic, Hebrew, Persian and Urdu mirror the page (`<html dir="rtl">`, P25.6). Styles use logical
properties only (`margin-inline-start`, `inset-inline-end`, `text-align: start`); what moves along a line
multiplies by `--md-dir` (1 or -1), and icons that point somewhere are mirrored. `lineKey(key)` turns the
arrow keys around. Codes, addresses, phone numbers and charts stay left to right. People's own texts
follow their own language (`dir="auto"`), and `t()` isolates a Latin name inside an Arabic sentence.
Dates and numbers are those of the language with the Gregorian calendar and digits 0 to 9, as in PDFs.
Noto Sans Arabic draws Arabic letters; it loads only when a page has some. The main screens are compared with
pictures in Arabic (`e2e-screens/translated.spec.ts`).

Reports have the direction of the language they are made in: Typst's `start` and `end`, and Noto
Naskh Arabic beside the serif (`modora/fonts`).

---

## 11. Testing

```python
from modora.tests import TransactionCase, tagged

@tagged("shop")
class TestOrder(TransactionCase):            # each test runs in a transaction that is rolled back
    def test_total(self):
        order = self.env["shop.order"].create({"customer_id": self.env.ref("contact.demo_alice").id,
            "line_ids": [Command.create({"product": "A", "quantity": 2, "price": 5})]})
        self.assertEqual(order.amount_total, 10)

    def test_list_read_queries(self):
        with self.assertQueryCount(2):       # performance contract: search+fetch, then customers
            self.env["shop.order"].search_fetch([], ["customer_id"]).mapped("customer_id.name")
```
- **`TransactionCase`** (`modora.tests`): the class runs in one transaction rolled back at the end (`setUpClass` may create shared records), each test in a savepoint rolled back after it; `self.env` is a superuser environment; `assertQueryCount(n)`, `run_jobs()` (the jobs the test queued, §9.1) and `ref(xml_id)` help. Tags: `@tagged("slow", "-standard")`; every class is `standard` unless tagged `-standard`.
- **Where tests run.** The class gets its registry from `modora.tests.case.registry_provider` (a context variable). `modora test -d <db> [-i module] [--tags spec]` creates and initializes the database when missing (with demo data unless `--without-demo`), installs the modules the tags or `-i` name, runs the selected tests of the addons' `tests` packages (`modora/addons/<name>/tests/test_*.py`) on it and exits with 1 on a failure. Under pytest, the `modora.tests.fixtures` plugin gives each addon a fresh database with the addon and its demo data (SQLite, or a PostgreSQL schema with `--db=pg`; `MODORA_ADDONS_PATH` is honoured), so the same classes run in the repository's test suite. The plugin imports a test file inside an addon folder (a package holding `__manifest__.py`) as `modora.addons.<name>.…`, whatever the folders above it are called; pytest would otherwise name it after its folders (`shop.tests.test_order`) and import the addon a second time.
- **Outside calls.** The fixtures turn `ConnectionHeld` (§3.1) into an error, so a test fails when an email, a webhook or a model is called while a database connection waits.
- **Tag specs** (`--tags`): comma-separated `[-][tag][/module][:Class[.method]]`. `/shop` runs the standard tests of `shop`, `slow` the classes tagged `slow`, `/shop:TestOrder.test_total` one test (even one tagged `-standard`), `-slow` excludes; without a positive spec the standard tests of every installed module run.

CI runs every addon's tests on PostgreSQL and SQLite, plus benchmark baselines that fail on a regression of more than 20%.

---

## 12. Performance design and evidence

Measured 2026-11-27 on the development machine (Windows 11, Python 3.14.6, SQLite 3.50, PostgreSQL 17.11 on localhost), with later rows from the Linux development server (PostgreSQL 18). Reproduce with `tools/bench/run.py` (§11); the reference flows and their profile are in [`docs/benchmarks.md`](docs/benchmarks.md).

| Test | Result | Design decision |
|---|---|---|
| 200k rows read: raw / SQLAlchemy Core / SQLAlchemy ORM | 234 / 322 / **1594 ms** | SQLAlchemy Core only |
| Insert 50k: Core / ORM | 192 / **1860 ms** | — |
| Field access over 200k: descriptor-based ORM / dict / bulk `mapped` / numpy | 395 / 65 / 31 / 3 ns per record | Keep the descriptor path short; provide bulk APIs. Rust can't speed up per-field access. |
| JSON dumps 100k rows: json / orjson / msgspec | 126 / **25** / 33 ms | orjson everywhere |
| 200k rows → JSON: dict + json / dict + orjson / **DB-built** | 551 / 395 / **123 ms** | DB-built JSON fast path |
| Form view: 150 nodes + 180 xpath inheritances (lxml) | 13 ms per cache fill | Compile at install, combine with cache |
| 8 threads CPU-bound: GIL / free-threaded | ×0.9 / ×3.8 (but 1.9× slower single-thread) | Processes now, thread-safe code |
| Shop list + form reads, 1 → 4 threads (P9.5): GIL / 3.14t, SQLite and PostgreSQL 18 | SQLite 0.61× / 0.77×; PostgreSQL 1.06× / 1.60×, with 3.14t 20–25% slower in one thread | Process workers stay the default; lxml re-enables the GIL on 3.14t |
| Typst 500-row table → PDF | 86 ms | Typst default |
| WeasyPrint import on Windows | ❌ (Pango missing) | Optional plugin only |
| PostgreSQL 17: 200k rows read: raw psycopg / Core / SQLAlchemy ORM | 328 / 361 / **1814 ms** | Confirms Core only on PostgreSQL |
| PostgreSQL 17: 200k rows → JSON: dict + orjson / `json_agg` | 608 / **675 ms** | Raw rows → dicts is as fast as `json_agg` on PostgreSQL; the comparison that matters is with the ORM path (next row) |
| API list read of 10k records × 8 fields, cold cache (`run.py --only api,pgapi`, SQLite 3.54, PostgreSQL 18, Linux): `search_read` + JSON encoder / DB-built JSON | SQLite 182–197 / **60–62 ms** (3.0–3.2×), PostgreSQL 246–265 / **82–86 ms** (3.0–3.1×), identical output; SQLite 3.46 (`printf` floats) about 2× | Fast path on both databases (P5.7) |
| Modora ORM, 10k records, SQLite / PostgreSQL | create 233 / 753 ms, cold search+read 54 / 69 ms, cold `mapped` through a Many2one 61 / 65 ms (3 queries), write+flush 69 / 233 ms | Batch design holds; PostgreSQL writes are bound by per-row round trips (below) |
| Id lists on PostgreSQL: `IN (:p1, …, :p1000)` / `= ANY(:ids)` (one text array parameter) | cold `mapped` over 10k records 123 / 53 ms | `modora.db.functions.in_ids`; prefetch batches of 10,000 records |
| PostgreSQL 18, 10k ids over a 10k-row table, fresh / updated and analyzed: `id = ANY(CAST(:ids::VARCHAR AS INTEGER[]))` / `id IN (SELECT unnest(…))` / `id = ANY(CAST(:ids AS INTEGER[]))` (untyped parameter) | SELECT 6,400 / 15 / **9 ms** and 6,900 / 14 / **12 ms**; DELETE 7,050 / 118 / **103 ms** and 7,940 / 146 / **104 ms**. A text-typed parameter makes the array a run-time conversion searched linearly per row in a sequential scan; typed by the cast, the server hashes it. The `unnest` hash join made the benchmark's cascading `unlink` 1.4–2x slower | `in_ids` renders `= ANY` over an untyped parameter cast to `INTEGER[]` |
| PostgreSQL batched UPDATE of 10k rows: pipelined `executemany` / `UPDATE … FROM unnest(arrays)` / Core `VALUES` construct | 194 / **72** / 1367 ms (loopback round trip 0.4 ms) | Flushes use `unnest` on PostgreSQL (`modora.db.functions.update_rows`, P9.1) |
| PostgreSQL 18 INSERT of 20k rows × 8 columns, pages of 1,000: multi-row `VALUES` / `INSERT … SELECT … FROM unnest(arrays) WITH ORDINALITY` | 3,740 / **842 ms**; the driver parses each page's thousands of placeholders | `insert_returning_ids` sends one array per column (P9.1); 10k shop orders are created 14.6× faster |
| Access per transaction: rules + implied groups read again / an `AccessSnapshot` per registry checked against a stamp | about 10 queries / **1 query** per transaction (a form load 3.9× faster) | `sys.access` snapshot, bumped at commit by changes to rules, groups and memberships (P9.1) |
| Authentication per request (shop over HTTP, PostgreSQL in Docker, in-process): ORM reads of the session, its user and the user's preferences / one joined query / a per-process `Credential` cache checked against the session stamp | 5.5–8.5 / — / **0.2 ms** | Session stamp in `sys_registry_signal`, bumped at commit (P9.7) |
| Pool checkout with `pool_pre_ping` / ping only after 30 s unused (one round trip about 0.5 ms) | 1.5 / **0.2 ms** per request | Idle-only ping; lost connections rerun the request (P9.7) |
| Search of all 9,000 shop orders (ids only, `date desc, id desc`): result rows / driver rows / `array_agg(id ORDER BY …)` with an index matching the order | 21.4 / 18.0 / **6.6 ms** | Unlimited searches return one array on PostgreSQL; other searches read ids straight from the driver; order indexes in the apps (P9.7) |

| Autocomplete over 50,000 contacts on PostgreSQL (`name_search`, over HTTP): `ILIKE` on the name / the same with the condition of the search index | a name found late 83 / **15 ms**, no match 92 / **15 ms**, a common text about 14 / 15 ms, a text in thousands of names 65 / 65 ms (they are sorted by name) | The index condition is added to filters on `_search_fields` |
| The session request of each page load: `has_group` by reading external ids and implied groups / from the `AccessSnapshot` | 10 / **4 queries**, 34 / **18 ms** over HTTP | Groups by external id are part of the snapshot |
| An order of 1,000 lines, CPU per request: opened / one line changed on screen / saved | 33 / 35 / 49 → **24 / 28 / 38 ms** | `mapped` in one pass over the cache, children cached column by column, without who wrote them |
| Memory of `modora run` with one worker (sum of RSS): after start / after three lists of 10,000 rows and imports of 5,000 | 178 / 216 → **136 / 156 MB** | The supervising process without the framework; `malloc_trim` after heavy work (`MALLOC_ARENA_MAX` and a lower trim threshold changed nothing) |
| 8 keep-alive clients on 4 workers: connections as they fall / exactly two per worker (three pairs) | 178–206 / 172–200 req/s, p95 78–100 / 75–106 ms | No gain from an even spread: nothing built. On the shared test server even a fixed piece of CPU work takes up to 2× its median in the slowest 5% |
| The workload of §12.1, CPU per action (web server + PostgreSQL, one person): before P20.6 / after | 128 / **99 ms**; the board 354 / **180 ms** and 39 / **11 queries** | `read_board`, companies behind the access stamp, one rule check per transaction, longer pauses between reloads |
| 160 people on one server of 4 vCPU, before / after P20.7: instructions a second; processors of the web servers / of PostgreSQL | 4.4 → **2.9 billion**; 1.95 / 1.26 → **1.65 / 0.85** | Reads of one moment in one request, board columns without a limit, a move does not score the deal again |
| Shop list + form reads on PostgreSQL 18, 1 / 4 threads: 3.14 with the GIL / 3.15t | 25–27 / 35–40 req/s against **20–23 / 21–28** | Process workers stay the default (P20.6) |

### 12.1 The workload: 500 people
The target for several servers (P20). `tools/bench/load.py` plays it against any address.

**Machines.** Two web servers with 4 vCPU and 8 GB each, one PostgreSQL server with 4 vCPU and 8 GB on SSDs, all in one data centre. The database holds 5,000 orders, 100,000 deals and 200,000 contacts.

**People.** 500 are signed in at the same time. Each has a page open with its live connection (WebSocket) and starts an action every ten seconds on average, so 50 actions a second. Like the web client, a page that shows a list or a board reads it again after somebody else's change. An action is every request the client sends for it.

| Action | Share | Target (p95) |
|---|---:|---:|
| open a record | 24% | 400 ms |
| open a list | 22% | 400 ms |
| save a change | 13% | 500 ms |
| search a list or a customer | 12% | 400 ms |
| open the board of deals | 7% | 800 ms |
| write a message / open a room | 6% / 4% | 400 ms |
| create an order or a contact | 4% | 600 ms |
| move a deal on the board | 4% | 500 ms |
| open a dashboard | 2% | 1.5 s |
| load the page | 1.2% | 1 s |
| print an order (PDF) | 0.6% | 2 s |
| import 200 contacts | 0.2% | 5 s |
| a page reads its screen again after a change | | 1.5 s |
| a message reaches an open page | | 1 s |

**Errors.** At most 0.1% of the requests fail; an answer 409 or 503 counts as failed.

The results are in [`docs/benchmarks.md`](docs/benchmarks.md). The development server has 4 vCPU for the web servers, PostgreSQL and the load together, a third of the processors above, so a run there says less than the target asks. There 80 people met the targets for an hour (one was missed by 4%), with the processors 40% busy. With the cheaper requests of P20.7, 160 people miss one or two of fifteen in a minute, where they missed eight and nine, at 65% busy. 100 people keep about 1.0 vCPU of the web servers and 0.5 of PostgreSQL busy, so 500 would keep the machines above about 65% busy too: close, but not shown. The run with 500 people comes after release 0.3 (PLAN, *Later*).

### Rust strategy
- **Now:** use existing Rust/C libraries: Granian, orjson, Typst, minijinja, python-calamine, psycopg-c, lxml, rapidfuzz.
- **`modora-speedups`** (`packages/modora-speedups`, PyO3 + maturin, optional; P9.3): native code for hot spots that profiling shows, each with a pure-Python twin in `modora.tools._py_speedups` and one shared test suite run against both. It is excluded from the uv workspace, so `uv sync` never needs Rust; the `Speedups` workflow (when the crate, its Python twin or the shared tests change, and once a week; not a part of CI) builds wheels for Linux, Windows and macOS with `maturin-action` and runs the shared tests against each. `modora.tools.speedups` picks the native function only when the package is installed **and** the function is listed in `NATIVE_FASTER` after measuring (`MODORA_NO_SPEEDUPS=1` forces Python, `MODORA_SPEEDUPS=all` forces native, to compare):
```python
from modora.tools.speedups import encode_rows, IMPLEMENTATIONS   # {"encode_rows": "python"}
```
- **Measured (P9.4).** The reference-flow profile (`docs/benchmarks.md`) shows the remaining CPU time in the ORM's per-record descriptor path, which stays in Python by design, and in round trips; JSON encoding is 10 ms of a 10,000-row list load, CSV/XLSX cell conversion 0.9 s of a 14 s import. The first candidate, `encode_rows` (rows → a JSON array of objects without building dicts), takes 22.3 ms for 10,000 rows × 6 columns against 15.8 ms for dicts + orjson, so no native code is used yet; the crate keeps it as the tested pipeline example.
- **Never:** Rust in field descriptors, recordset iteration or business logic.
