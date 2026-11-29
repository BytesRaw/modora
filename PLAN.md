# Modora Implementation Plan

> Work through this top to bottom. Each task has an ID that commits and PRs can refer to (for example `P2.4`). The design is in [`ARCHITECTURE.md`](ARCHITECTURE.md).
>
> **Legend:** `- [ ]` todo · `- [~]` in progress · `- [x]` done · `- [-]` dropped (say why). A task is **done** only when its *Done when* line is true.
>
> **Clean-room rule (ARCHITECTURE §1.1):** everything is written from scratch. Don't copy code, tests, data, schema or model names from other frameworks.

## Progress

| Phase | Goal | Milestone | Status |
|---|---|---|---|
| P0 | Decisions | — | ☑ (8/8) |
| P1 | Repository and tooling | — | ☑ (6/6; CI green on GitHub) |
| P2 | ORM core | — | ☑ (12/12; green on SQLite and PostgreSQL 17, 184 tests; CI A/B bench gate green) |
| P3 | Module system and data loader | — | ☑ (5/5; green on SQLite and PostgreSQL 17) |
| P4 | `base` addon + shell | **M1: `modora shell` on SQLite and PostgreSQL** | ☑ (6/6; M1 reached; green on SQLite and PostgreSQL 18, 276 tests) |
| P5 | Server, sessions, RPC, REST | — | ☑ (8/8; green on SQLite and PostgreSQL 18, 350+ tests) |
| P6 | Views and React client | **M2: `contact` app usable in the browser** | ☑ (12/12; M2 reached; end-to-end tests green on SQLite and PostgreSQL 18) |
| P7 | Platform services | — | ◐ (4/8) |
| P8 | Reference apps | **M3: `shop` app: order → confirm → PDF → email** | ☐ |
| P9 | Performance and Rust | **M4: published benchmarks** | ☐ |
| P10 | Release | **M5: `uv add modora` on PyPI** | ☐ |

---

## P0: Decisions
- [x] **P0.1 License:** **Apache-2.0** for every Modora package, with no open-core split. Chosen over MIT for its patent grant and contribution terms, which help as the project grows. `LICENSE` + `NOTICE` added; `license = "Apache-2.0"` goes into each `pyproject.toml` as part of P1.1.
- [x] **P0.2 Contribution policy:** clean-room rule + DCO sign-off + OSI-only dependency licenses, written in `CONTRIBUTING.md`. *Done when:* committed; the CI license check is planned in P1.3.
- [x] **P0.3 Naming:** core model namespaces `sys.*`, `auth.*`, `org.*`, `locale.*`, `contact.*` (ARCHITECTURE §5.4) and magic columns `create_uid`, `create_date`, `write_uid`, `write_date` (§4.10) are final.
- [x] **P0.4 Multi-DB:** one server serving many DBs (registry per DB, `dbfilter`). **Confirmed.** Each database gets its own `Registry` (its own installed module set, composed classes and SQLAlchemy metadata), built lazily on first use and guarded by a lock. Requests pick the DB by host/`dbfilter`/header; a single-DB deployment is just `dbfilter` matching one name. This is what lets SaaS-style hosting and per-tenant module sets scale without separate processes.
- [x] **P0.5 Frontend:** React 19 + TanStack. **Confirmed.** React 19 + TypeScript + Vite, TanStack Query/Router/Table/Virtual, Radix UI primitives. It has the largest ecosystem for third-party widgets, virtualized lists handle 10k+ rows, and the client stays a metadata interpreter so addons ship prebuilt widgets through the import map (ARCHITECTURE §10).
- [x] **P0.6 Concurrency model:** sync ORM in a thread pool under ASGI, process workers, thread-safe code. **Confirmed.** The ORM API stays synchronous (lazy relational reads need it, §3.3); Starlette runs handlers in a thread pool, Granian scales with worker processes, and the code is thread-safe from day 1 (no mutable module-level state, per-DB registries, one env per request) so the free-threaded build can become the default once P9.5 measures it.
- [x] **P0.7 Private notes:** personal concept and reference notes stay local and are git-ignored (`.gitignore` → "Private notes" section).
- [x] **P0.8 README:** project pitch, feature overview and quick start. *Done when:* committed.

## P1: Repository and tooling
- [x] **P1.1** uv workspace: `packages/modora` (core, src layout), `addons/*` (separately packaged addons; first-party addons are built into `modora`, ARCHITECTURE §5.1), `tools/`. `frontend/` is created in P6.4. *Done when:* `uv sync` works on a clean checkout.
- [x] **P1.2** ruff, pyright (basic), pytest (+ xdist, cov; `--db` sqlite/pg switch in root `conftest.py`), pre-commit (local hooks), `.editorconfig`. *Done when:* `uv run ruff check` and `uv run pytest` pass on the skeleton.
- [x] **P1.3** CI matrix (`.github/workflows/ci.yml`; green on GitHub from `47aa204`): SQLite with Python 3.13 / 3.14 on Linux and Windows and 3.14t on Linux, PostgreSQL 16 with 3.14 on Linux, plus a dependency license check (OSI-approved only, `tools/check_licenses.py`). *Done when:* a green CI run.
- [x] **P1.4** Typer CLI skeleton (+ `modora config`, which prints the effective config and each value's source): `--version`, plus `shell`, `run`, `module`, `db`, `jobs`, `test`, `i18n`, `scaffold` stubs. *Done when:* `uv run modora --help` lists them.
- [x] **P1.5** Config loader (`modora.config`): CLI > `MODORA_*` env > `modora.conf` (INI) > defaults. *Done when:* precedence unit tests pass.
- [x] **P1.6** Benchmark harness `tools/bench/` (`run.py` prints one table, saves JSON, compares with a baseline; `bench_pg.py` adds PostgreSQL, run locally on PostgreSQL 17, results in ARCHITECTURE §12; the CI `bench` job uploads `bench-results-<sha>`, kept 90 days) (SQLAlchemy ORM vs Core vs raw, JSON encoders, descriptor access, view inheritance, Typst), with **PostgreSQL** runs added. *Done when:* `uv run python tools/bench/run.py` prints a table and CI keeps the results.

## P2: ORM core
- [x] **P2.1 DB layer:** `modora.db` Cursor over SQLAlchemy Core connections (psycopg 3 / sqlite3): `execute`, fetch*, savepoints, commit/rollback, pre/post-commit hooks, `modora.db.errors`, the `sql()` helper with named binds. *Done when:* the cursor test suite is green on both DBs.
- [x] **P2.2 Fields:** descriptor base + `Char, Text, Html, Integer, Float, Monetary, Boolean, Date, Datetime, Selection, Json, Binary, Many2one, One2many, Many2many`, typed as generics, with the column mapping from ARCHITECTURE §4.6. *Done when:* per-field conversion tests (Python ↔ cache ↔ DB) pass on both DBs.
- [x] **P2.3 Model classes and registry:** `Model`, `TransientModel`, `AbstractModel`; a registry per DB with class composition; `_inherit` (extend in place), `_name` + `_inherit` (mixins), `_inherits` (delegation). *Done when:* a three-module extension chain resolves `super()` correctly, and two registries with different module sets coexist.
- [x] **P2.4 Environment and recordsets** (equality is set-based, ARCHITECTURE §4.12): env (`cr`, `uid`, `context`, `su`), `sudo`/`with_user`/`with_context`/`with_company`, recordset operations (`filtered`, `mapped`, `sorted`, `grouped`, set ops, `ensure_one`, `exists`). *Done when:* the recordset API tests pass.
- [x] **P2.5 Cache, prefetch, flush:** transaction cache, batch prefetch, buffered writes, `flush_*`, `invalidate_*`. *Done when:* `assertQueryCount` proves a single query for `orders.mapped("customer_id.name")`.
- [x] **P2.6 CRUD:** `create` (batch), `browse`, `read`, `write`, `unlink`, `copy`, `default_get`, `new` (in-memory records), `Command`. *Done when:* the CRUD tests pass, including x2many commands.
- [x] **P2.7 Domains:** list syntax → AST → normalization → SQLAlchemy Core (joins for dotted paths, `any`/`not any`, `child_of`/`parent_of`), ordering, `search`, `search_count`, `search_read`, `read_group` (with aggregates). *Done when:* the domain test suite passes on both DBs.
- [x] **P2.8 Computed fields:** `@api.depends` trigger tree compiled per registry, stored/non-stored computes, `related`, `inverse`, `search`, `precompute`, recompute on flush. *Done when:* the dependency-chain tests pass (x2many, related, deep paths).
- [x] **P2.9 Constraints and onchange:** `@api.constrains`, `models.Constraint`/`Index`/`UniqueIndex` table objects, `@api.onchange` + the `onchange()` RPC on new records. *Done when:* the tests pass.
- [x] **P2.10 Schema sync:** SQLAlchemy `Inspector` + DDL: create/alter tables and columns, m2m tables, FKs with `ondelete`, indexes, constraints; drop on uninstall. *Done when:* a model change is applied idempotently on both DBs.
- [x] **P2.11 Access control** (minimal `auth.user`, `auth.group`, `sys.access`, `sys.external_id` in `modora/addons/base`; P4.1 completes them): `sys.access` (operations + domain), enforcement in CRUD/search, field `groups=`, `@api.private`/`@api.readonly`. *Done when:* the access tests pass.
- [x] **P2.12 Performance contracts** (`assert_query_count` contracts on 10k records in `tests/orm/test_performance.py`; `tools/bench/bench_orm.py` + `baseline.json`, CI gate: `tools/bench/ab.py` runs the suites of the commit and of a reference commit (`baseline.json` `meta.reference`) on the same runner, fastest of 3 rounds, since recorded timings did not carry over between runners; it caught `unlink` 1.4x slower from the `unnest` id lookup, fixed; green on GitHub): `assertQueryCount`, baselines for create/read/write/compute of 10k records. *Done when:* CI fails on a regression of more than 20%.

## P3: Module system and data loader
- [x] **P3.1 Discovery:** entry points (`modora.addons`) ∪ `--addons-path`; `modora.addons.__path__` extension (`modora.modules.discovery`; addons-path folders win over installed addons; `base` is declared as an entry point of the `modora` distribution). *Done when:* an addon from a wheel and one from a folder both import as `modora.addons.<name>`.
- [x] **P3.2 Manifest:** parse and validate keys (ARCHITECTURE §5.2; `ast.literal_eval`, never executed). *Done when:* invalid manifests produce clear errors.
- [x] **P3.3 Loader:** dependency graph, `sys.module` states, install / upgrade / uninstall, `pre_init`/`post_init`/`uninstall` hooks, registry rebuild + sequence signalling between workers (`modora.modules.Loader`, `Registries`; `sys.module`, `sys.module.dependency`, `sys.model` and `sys.model.field` added to `base` because the loader needs them to know what each module owns). *Done when:* install → uninstall → reinstall of a test module leaves no leftover tables or external IDs.
- [x] **P3.4 Data loader:** Python data modules (`record`, `ref`, `Command`, `call`, `delete`, `menu`, `action`) + CSV (named after the model), `NOUPDATE`, demo data with `--with-demo`, `sys.external_id`, obsolete records deleted on upgrade, batched creates. *Done when:* the loader tests pass (update vs noupdate, references across modules).
- [x] **P3.5 Migrations:** `migrations/<version>/{pre,post,end}_*.py`, each with `migrate(env, version)`. *Done when:* upgrading a test module from 0.1 to 0.2 runs its scripts in order.

## P4: `base` addon + shell (Milestone M1)
- [x] **P4.1** `base` framework models (`sys.*`, `auth.user`, `auth.group`, `org.company`; ARCHITECTURE §5.4) (users with companies, language and timezone; groups with `implied_ids`, used by access checks; `org.company` with branches and an attachment logo; `sys.lang`, `sys.menu`, `sys.action`. The other `sys.*` models arrive with their features: `sys.session`/`sys.api_key` P5.2, `sys.view` P6.3, `sys.job` P7.2, `sys.cron` P7.3).
- [x] **P4.2** `base` data: admin user, root user, default company, core groups, languages (+ a demo user, `database.uuid`, and `sys.access` rules for the base models; ARCHITECTURE §5.6).
- [x] **P4.3** `locale` addon: countries, states, currencies, rates (data from an open source with a compatible license, e.g. ISO data through `pycountry`, LGPL-2.1, or Unicode CLDR; record the license in `NOTICE`). (built-in `modora/addons/locale`: ISO codes and names from pycountry and CLDR symbols, decimals and country currencies from Babel, both read at install time and recorded in `NOTICE`; first-level subdivisions as states; rate lookup in one query, conversion and rounding; upgrading the 4,000 records takes 0.9 s.)
- [x] **P4.4** `sys.sequence`, `sys.config`, `sys.attachment` + file store (content-addressed `modora.tools.filestore` with a grace-period garbage collector, database fallback without `data_dir`, `fields.Binary(attachment=True)`).
- [x] **P4.5** `modora db init|drop|dump|load` and `modora module install|upgrade|uninstall|list`. *Done when:* the CLI tests pass. (Also `db duplicate`; database names resolve against the configured URL; `modora.db.manage` creates/drops/copies databases; `modora.modules.archive` dumps to a portable zip that loads into SQLite or PostgreSQL.)
- [x] **P4.6** `modora shell` (IPython/ptpython, `env`, `Command`), default `-d sqlite:///modora.db`. *Done when:* the ARCHITECTURE §9.5 shell example works on SQLite and PostgreSQL. **→ M1** (`tests/cli/test_shell.py` runs the example against a test `shop` addon, since the real one is P8.1; standard input that is not a terminal runs as a script.)

## P5: Server, sessions, RPC, REST
- [x] **P5.1** Starlette app factory, `modora run` with Granian/Uvicorn, DB-selection middleware, one transaction per request with retry on serialization failure. (`modora.http.server`: `Server`, `create_app`; databases chosen by header, `?db=`, cookie, the configured one or the only one matching `dbfilter` with `%h`/`%d`; `max_request_size`; 5 retries with random backoff; `modora run -i/-u --server --dev reload|debug`; `tests/cli/test_run.py` runs Granian in a subprocess.)
- [x] **P5.2** Sessions (`sys.session`), login/logout, CSRF, argon2 password hashing, API keys (`sys.api_key`). (Tokens stored as SHA-256 in `private=True` fields, a new field option that also blocks domain searches on hidden fields; sliding 7-day sessions; CSRF token derived from the session token; `change_password` ends other sessions; `base.user_public` for anonymous visitors; `db init --admin-password`.)
- [x] **P5.3** `@route` controllers (`type="json"|"http"`, `auth="user"|"public"|"bearer"`), inheritable through Python classes, plus a `request` object. (`modora.http.routing`: also `auth="none"`, `methods`, `csrf`; controllers of the installed modules are composed per database like models; `request` is a context-variable proxy.)
- [x] **P5.4** `/rpc/<model>/<method>` with public-method rules. *Done when:* the curl example in ARCHITECTURE §8 works. (Checked against a real `modora run` in `tests/cli/test_run.py` and with curl; body validated with msgspec; client `allowed_company_ids` checked.)
- [x] **P5.5** `web` client RPC: `get_views`, spec-based `search_read`/`read`, `save`, `onchange`, `read_group`, `name_search`, session info. (Methods of every model in `modora.orm.client` (`fields_get`, `get_views` with generated defaults until P6.3, `read_spec`, `search_read_spec`, `save`, `name_search`, `read_group_spec`); `/web/session/info` in `base`; the `web` addon itself arrives with the bundle in P6.4.)
- [x] **P5.6** REST `/api/v1` + OpenAPI generated from `sys.model.field`. (`modora.http.rest`; the OpenAPI 3.1 document is built from the registry's fields, the data `sys.model.field` holds, once per registry.)
- [x] **P5.7** orjson responses + DB-built JSON fast path for eligible list reads (risk: `json_agg` measured slower than dict + orjson on PostgreSQL 17, ARCHITECTURE §12; keep the fast path only where it wins). *Done when:* the benchmark shows ≥ 3× on 10k-row reads vs the dict path, with identical output. (`modora.orm.json_read`; `run.py --only api,pgapi`: SQLite 3.54 3.0–3.2×, PostgreSQL 18 3.0–3.1×, output checked equal; it wins on both, so both use it. SQLite before 3.51 and Windows builds embed floats with `printf` for exactness, about 2×.)
- [x] **P5.8** Attachment download/upload streaming. (`modora.http.content`: file store files streamed after the commit with Range, ETag/304 and forced downloads for HTML/SVG/XML; `/web/content/<model>/<id>/<field>`; uploads streamed into the file store with `FileStore.write_stream`.)

## P6: Views and React client (Milestone M2)
- [x] **P6.1** `ui.*` builders + `@view` decorator + validation (fields exist, names unique). (`modora.ui` nodes with a `{"tag", "attrs", "children"}` JSON form; `@view(id, type, inherit_id, mode, priority)` methods collected per model definition into `registry.views`; `modora.views.validate` checks tags, attributes and values per view type, fields (subviews against the comodel), buttons and unique names, with the path in errors. Inheriting views are validated once combined, P6.3.)
- [x] **P6.2** Expression language → JSON AST (server-side parser + shared test vectors for the client evaluator). (`modora.views.expressions`: a Python-expression subset parsed with `ast` into `lit`/`var`/`ctx`/`op` trees, a reference evaluator with JavaScript-compatible rules, `tests/views/expression_vectors.json`; view validation parses every expression and checks its names against the model, ARCHITECTURE §6.5.)
- [x] **P6.3** `sys.view` storage, inheritance engine (lxml xpath + `ui.after`/`before`/`inside`/`replace`/`attributes`), combine-on-read cache keyed on (view, registry sequence, lang). (`sys.view` in `base`; the loader stores each module's views through the data loader before its data files and validates the combined views of the models involved; `modora.views.inheritance` matches generated selectors in Python and other XPath with lxml, loaded on demand so free-threaded builds keep the GIL off; `get_views` serves stored, combined, compiled views cached per registry, without unreadable fields; 180 inheritances over 140 fields combine in about 30 ms, once per cache fill. Also fixed: SQLite uninstall dropping tables that reference each other.)
- [x] **P6.4** Frontend scaffold: Vite + React 19 + TS, TanStack Query/Router, RPC client, session, action manager, menus (`sys.menu`), window actions (`sys.action`). (pnpm workspace `frontend/` with `@modora/expr`, `core`, `fields`, `views` and `apps/web`; the `web` addon serves the page and addon static files without a database and lists addon modules in the session info; `sys.menu.load_menus` and `sys.action.load_action`; the URL holds the state.)
- [x] **P6.5** View interpreters: list (TanStack Table + Virtual), form, search (filters, group-by, facets), kanban. (Lists with sorting, paging, selection, totals, nested groups and handle reordering; forms with `onchange` only for fields marked `on_change` by `fields_get`, inline x2many editing and buttons; search facets, filter groups, group-bys and `search_defaults`; kanban columns with drag and drop.)
- [x] **P6.6** Field widget registry (ARCHITECTURE §10 list). (`registry.fields` in `@modora/core`; every listed widget plus `json`; unknown widgets fall back to the field type's.)
- [x] **P6.7** Addon widgets through the import map. *Done when:* a sample addon ships a custom widget without rebuilding core. (`addons/widget_example`, a separately packaged addon: a hand-written ES module registers `color_swatch` and view inheritance puts it on the contact tag views; the end-to-end test checks it loads and edits tag colours.)
- [x] **P6.8** Bundle shipped in the `modora` wheel. *Done when:* `pip install modora` + `modora run` serves the UI with no Node installed. (The git-ignored build is a hatch artifact of the wheel; checked locally and by the CI `wheel` job: a clean environment with only the wheel's `bin` on `PATH` serves a working client.)
- [x] **P6.9** Views for `base` (users, groups, companies, modules, settings) + the **`contact` addon**. *Done when:* create, edit, search and group contacts work in the browser on PostgreSQL and SQLite. **→ M2** (Settings app in `base` and `locale`; built-in `contact` addon with demo data; `pnpm e2e` (Playwright) passes on SQLite and PostgreSQL 18, and the CI `e2e` job runs both.)
- [x] **P6.10** The web client builds itself in a source checkout. *Done when:* in a fresh clone with no system Node or pnpm, `uv sync` then `uv run modora run` builds and serves the client, and `uv build` makes an sdist and a wheel that carry it. (`uv sync` installs Node.js from `nodejs-wheel-binaries`, the `web` dependency group; `modora.cli.webclient` finds pnpm, builds when the bundle is missing or older than `frontend/`, and backs `modora run` (`--build`/`--no-build`), `modora web build` and the hatch build hook of the wheel and sdist; ARCHITECTURE §10. Checked on a fresh copy of the repository on Linux.)
- [x] **P6.11** Shell and profile. *Done when:* the apps button returns to the home screen of apps, an app's menus show in a sidebar, and users change their own name, email, language, timezone, theme (system, light, dark) and password from the user menu. (`auth.user.theme` and `update_preferences` (only `SELF_WRITEABLE` fields of the own record); the theme in the session info; light and dark colour sets; `e2e/shell.spec.ts`.)
- [x] **P6.12** Readable client addresses. *Done when:* `/web/<action>[/<id>]…` addresses open the actions and records they name, keep the breadcrumbs of every action opened in turn across a reload, and a catch-all route cannot hide a narrower one. (`sys.action.path` with `action-<id>` as fallback; `load_action` by id, `action-<id>`, external id or path; `action_path` in `load_menus`; `/web/{path:path}` in the `web` addon; catch-all routes match last; `@modora/core` `address.ts` with unit tests; `e2e/shell.spec.ts`.)

## P7: Platform services
- [x] **P7.1** Bus: Starlette WebSocket + `LISTEN/NOTIFY` (PostgreSQL) / polling (SQLite). (`sys.bus` in `base`: messages inserted in one statement before commit, `pg_notify` on PostgreSQL; `modora.db.listen.Listener` and the per-database `modora.bus.BusHub` thread; `/websocket` with cookie (same origin) or API key authentication, `last` catch-up and `sys.bus._check_channels`; `sys.bus.poll` RPC; `bus` client in `@modora/core`; checked with Granian in `tests/cli/test_run.py`.)
- [x] **P7.2** `sys.job` queue, `with_delay()`, `modora jobs` workers, retries, dead-letter state. (`modora.jobs.JobRunner`: claim with `FOR UPDATE SKIP LOCKED`, run and mark done in one transaction, backoff retries, `failed` dead letter, `RetryableJobError`, lost-job recovery, `NOTIFY sys_job` wake-ups, `BEGIN IMMEDIATE` job transactions on SQLite; `modora jobs [--once]`, `modora run --job-workers`; `modora.tests.run_jobs`; Jobs screens in Settings › Technical.)
- [x] **P7.3** `sys.cron` on job workers. (Due crons queue one job each through a compare-and-set on `nextcall`, missed runs skipped; `run_now`; maintenance crons for the bus, sessions, jobs, the file store and wizards.)
- [x] **P7.4** Reports: `modora.report` components → Typst PDF / HTML; report actions in the client. (Components with escaped text, Typst compiled in an isolated folder, `@report` definitions stored as `sys.action` report actions at install, `/report/<format>/<report>/<ids>` as the user, the form's Print menu and report actions from buttons; `modora.tools.formatting` with Babel.)
- [ ] **P7.5** `mail` addon: messages, followers, activities, a chatter mixin, minijinja templates, SMTP sending through jobs.
- [ ] **P7.6** i18n: `_()`/`_lt()`, `.po` per module, translated fields, view-term extraction, `modora i18n import|export`.
- [ ] **P7.7** Import/export: CSV/XLSX (python-calamine to read, xlsxwriter to write) with a mapping preview.
- [ ] **P7.8** `modora test`: `TransactionCase`, `tagged`, run addon tests against a database (ARCHITECTURE §11).

## P8: Reference apps (Milestone M3)
These prove the framework and serve as documentation by example.
- [ ] **P8.1** `shop` (orders, lines, the confirm workflow, sequence, report, mail on confirm).
- [ ] **P8.2** `shop_discount`: extends `shop.order` fields, methods and views from a second module (the modularity showcase).
- [ ] **P8.3** End-to-end: create order → confirm → PDF → email queued and sent by a job, through the UI and through `/rpc`. **→ M3**
- [ ] **P8.4** (optional) More example apps: `project` (tasks, kanban), `inventory` (stock moves), each as an independent design.

## P9: Performance and Rust (Milestone M4)
- [ ] **P9.1** Profile the reference flows (py-spy/pyinstrument + SQL capture); publish the top-10 hot spots. Known candidate: flush large UPDATE batches on PostgreSQL with `unnest(arrays)` (2.7× faster than `executemany` locally).
- [ ] **P9.2** Benchmark suite: list load 80/1k/10k rows, form load, confirm ×1k, `read_group` dashboards, import 50k rows, all on PostgreSQL.
- [ ] **P9.3** Install a Rust toolchain (`rustup`); create `modora-speedups` (PyO3 + maturin); CI wheels for linux/windows/macos with `maturin-action`.
- [ ] **P9.4** Speedups, each with a pure-Python fallback and shared tests, only if P9.1 shows them: row batch → JSON encoder, CSV/XLSX conversion, domain normalization, compute trigger propagation.
- [ ] **P9.5** Free-threaded evaluation (3.14t / 3.15): benchmark a thread-mode server and decide the default.
- [ ] **P9.6** Publish `docs/benchmarks.md`. **→ M4**

## P10: Release (Milestone M5)
- [ ] **P10.1** Docs site: getting started, ORM guide, module guide, `ui.*` reference, API reference, deployment.
- [ ] **P10.2** `modora scaffold` templates (pyproject + manifest + model + view + access + test).
- [ ] **P10.3** Docker image (Granian + PostgreSQL), production config guide.
- [ ] **P10.4** Publish `modora` (with its built-in addons) to PyPI from a Bytesraw PyPI organization (trusted publishing), SemVer, changelog. **→ M5**
