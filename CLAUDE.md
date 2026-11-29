# CLAUDE.md

Guidance for AI coding agents (and humans) working in this repository.

## Project in one paragraph
Modora is an open-source (**Apache-2.0**) Python framework for modular business applications. It is a batch-oriented ORM (`_name`/`_inherit` models, recordsets, `self.env`, `@api.depends`, domains) plus a module system (manifests, dependencies, entry-point discovery), Python-defined views rendered by a React client, and a fast runtime (Granian, Starlette, SQLAlchemy Core, orjson, Typst). It supports PostgreSQL (production) and SQLite (development and tests).

**Status:** design and dev tooling are done. P0 (decisions) is complete. Continue with the first unchecked task in `PLAN.md`.

## Source of truth: read these first
| File | Use it for |
|---|---|
| `ARCHITECTURE.md` | The design: stack, ORM semantics, module system, views, APIs, conventions, performance rules. **Follow it.** If a task needs a design change, update ARCHITECTURE.md in the same change and say so. |
| `PLAN.md` | The ordered task list with IDs (`P2.4`) and *Done when* criteria. Work on the **first unchecked task in order** unless told otherwise. Tick it (`- [x]`) only when its *Done when* holds, and use `- [~]` for partial work. Update the phase row in the Progress table. |

## Hard rules
1. **Clean-room.** Write everything from scratch. Never copy code, tests, data files, schemas, model or table names, or docs text from other frameworks' source trees, including any checked out elsewhere on this machine. Re-implementing general concepts is fine.
2. **No references to other frameworks** in tracked files (code, comments, docs, commit messages). Modora's own names: `sys.*`, `auth.*`, `org.*`, `locale.*`, `contact.*`; example app `shop.*` (ARCHITECTURE §5.4).
3. **Private notes stay private.** The files under "Private notes" in `.gitignore` are personal notes. Don't commit them, and don't quote them in code or docs.
4. **Licensing.** Every new source file starts with `# SPDX-License-Identifier: Apache-2.0` (or `// SPDX-…` for TS/JS). New dependencies must have an OSI-approved license compatible with Apache-2.0; record notable ones in `NOTICE`.
5. **No SQLAlchemy ORM.** Use SQLAlchemy **Core** only (engine, pool, expressions, `Inspector`, DDL). Measured 7–34× slower otherwise (ARCHITECTURE §12).
6. **SQL safety.** Always use bind parameters; never build SQL from f-strings or `%` with values (ruff `S608` is enabled).
7. **Git.** Commit directly to `main`, one commit per finished task or task group, with the task IDs in the subject (`P2.4: environment and recordsets`). Committing and pushing are the agent's decision: don't ask first. Commit when a task's checks are green and push `main` right after (`git push origin main`). Don't sign off (no `-s`) and don't put the owner's name in the message or trailers.
8. **No AI references in commits.** Commit messages, trailers and PR descriptions must not mention AI tools or assistants: no `Co-Authored-By:` lines for them, no "generated with" footers. Commits carry no trailers at all.

## Environment
- **OS:** Ubuntu 26.04 LTS (dev server, working copy `/root/modora-project/modora`). Paths in code: `pathlib`, never hard-coded separators (CI also runs on Windows).
- **Python:** 3.14 (`.python-version`), supported `>=3.13`. A free-threaded 3.14t is installed through uv; give it its own environment so it never replaces `.venv`: `UV_PROJECT_ENVIRONMENT=$HOME/.venvs/modora-3.14t uv sync --python 3.14t --no-group pg --no-install-package orjson`, then `UV_PROJECT_ENVIRONMENT=$HOME/.venvs/modora-3.14t uv run --no-sync --python 3.14t pytest` (psycopg's binary driver has no 3.14t wheels and orjson refuses to build there; `modora.tools.json` falls back to the stdlib `json` module).
- **uv** manages everything (`~/.local/bin/uv`). Don't use bare `pip` or `python` for project work.
- **Node 22** and **pnpm 12** (global npm install) run the web client in `frontend/`; Playwright's Chromium is in `~/.cache/ms-playwright` for the end-to-end tests. Without them, `uv sync` still installs a Node.js (`nodejs-wheel-binaries`, the `web` group) that `modora web build` and `modora run` use to build the client.
- **PostgreSQL 18** runs locally on `localhost:5432` (listening on localhost only) with role `modora` / password `modora` (LOGIN, CREATEDB); use its databases `modora_test` (tests) and `modora_bench` (benchmarks) and leave other databases alone. Docker is not installed.
- **No Rust toolchain** yet. It's needed only from P9.3 (`rustup`).
- **Clean-room:** other frameworks' source trees on this machine (e.g. `/root/modora-project/odoo-master`) are off limits: never read, search or copy them (Hard rule 1).

## Repository layout
```
.
├── pyproject.toml          # uv workspace root (virtual): dev/bench groups, ruff/pytest/pyright/coverage config
├── uv.lock                 # committed lockfile, keep it in sync (`uv lock`)
├── conftest.py             # shared pytest options/fixtures (--db, db_url, pg_url, markers)
├── packages/modora/        # core distribution `modora` (src layout)
│   ├── src/modora/         #   framework code (orm/, db/, http/, cli/, tools/) + built-in addons/ (base, locale, web …)
│   └── tests/              #   framework tests (tests/addons/<name>/ for built-in addons)
├── addons/<name>/          # separately packaged addons only: reference apps, examples (ARCHITECTURE §5.1),
│                           #   e.g. widget_example (a prebuilt widget module, used by the e2e tests)
├── frontend/               # web client: pnpm workspace (packages/*, apps/web, e2e/), built into
│                           #   modora/addons/web/static/dist (git-ignored, shipped in the wheel)
├── tools/bench/            # benchmarks (bench_core.py, bench_threads.py)
├── .github/workflows/ci.yml
├── ARCHITECTURE.md · PLAN.md · CLAUDE.md · LICENSE · NOTICE
```

## Everyday commands
```bash
uv sync                                  # create/refresh .venv with dev tools (run after pulling)
uv run pytest                            # all tests on SQLite
uv run pytest -n auto                    # in parallel (pytest-xdist)
uv run pytest packages/modora/tests/test_smoke.py::test_version -q   # a single test
uv run pytest -m "not slow"              # skip slow tests
uv run pytest --cov                      # with coverage
uv run ruff check --fix .                # lint (+ autofix)
uv run ruff format .                     # format
uv run pyright                           # type-check (basic mode)
uv run pre-commit install                # once: run ruff + lock check on every commit
uv add --package modora <dep>            # add a runtime dependency to the core package
uv add --group dev <tool>                # add a dev-only tool
cd frontend && pnpm install              # web client dependencies (pnpm-lock.yaml is committed)
pnpm typecheck && pnpm test              # TypeScript check + Vitest (shared expression vectors)
pnpm build                               # build into modora/addons/web/static/dist (git-ignored)
uv run modora web build                  # the same from Python (also run by `modora run` when stale)
pnpm dev                                 # Vite dev server; proxies the API to localhost:8069
pnpm e2e                                 # Playwright end-to-end tests (after pnpm build), SQLite
MODORA_E2E_PG_URL=postgresql://modora:modora@localhost:5432/modora_test pnpm e2e   # PostgreSQL
```
**Before calling a task done:** `uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest`, all green, plus the PostgreSQL run below when the task touches the DB layer.

## Testing
- **Default backend is SQLite:** the `db_url` fixture gives a throw-away SQLite file per session.
- **PostgreSQL:** set `MODORA_TEST_PG_URL` and choose the backend with `--db=pg` (or `MODORA_TEST_DB=pg`). Each test gets its own schema, dropped afterwards:
  ```bash
  export MODORA_TEST_PG_URL=postgresql://modora:modora@localhost:5432/modora_test
  uv run pytest --db=pg
  uv run --group bench python tools/bench/run.py --pg-url postgresql://modora:modora@localhost:5432/modora_bench
  ```
  The core package depends on pure-Python `psycopg`; the C driver comes from the `pg` dependency group (default) or the `modora[postgresql]` extra.
- **Markers:** `pg` (skipped without `MODORA_TEST_PG_URL`), `sqlite_only`, `slow`, `bench`. Markers are strict, so register new ones in the root `pyproject.toml`.
- **Every DB-touching feature must pass on both backends.** CI runs SQLite on Linux and Windows (3.13, 3.14; 3.14t on Linux only) and PostgreSQL 16 on Linux.
- **Performance contracts:** use `modora.tests.assert_query_count` for every batch operation (ARCHITECTURE §11), so N+1 regressions fail tests. Timing gate: the CI `bench` job runs `tools/bench/ab.py`, which times the `orm`/`pgorm` suites of the commit and of a **reference commit** (`meta.reference` in `tools/bench/baseline.json`) in turn on the same runner, keeps each side's fastest of 3 rounds and fails on a case more than 20% slower. Timings, even as ratios to a Core reference, do not carry over between runners (CPU, disk, PostgreSQL in Docker), so never gate on recorded numbers. When a change is meant to make something slower, move `meta.reference` to that commit in the same change and say why. Locally: `git worktree add ../modora-reference "$(jq -r .meta.reference tools/bench/baseline.json)"` then `uv run --group bench python tools/bench/ab.py --reference ../modora-reference --pg-url …`.
- **ORM test fixtures** (`packages/modora/tests/orm/conftest.py`): `env` (shop models, rolled back per test), `data` (sample records), `make_registry(*definitions)` (own registry and database per test).
- **HTTP test fixtures** (`packages/modora/tests/http/conftest.py`): two databases (`one`, `two`) with test addons, `server`, `client` (Starlette test client), `login(client, ...)`, `rpc(client, model, method, ...)`, `api_key(login)`, and `env` (commits: call `env.cr.commit()` + `env.invalidate_all()` to see what requests committed).
- Deprecation warnings raised from `modora.*` are errors in tests.

## Benchmarks
```bash
uv sync --group bench
uv run --group bench python tools/bench/run.py                   # all suites, one table
uv run --group bench python tools/bench/run.py --only db,json --json out.json
uv run --group bench python tools/bench/run.py --pg-url postgresql://…   # + PostgreSQL suites
uv run python tools/check_licenses.py                            # dependency license check
uv run --no-project python tools/bench/bench_threads.py          # GIL build
uv run --no-project --python 3.14t python tools/bench/bench_threads.py   # free-threaded
```
`uv sync` without `--group bench` removes the bench packages again. That's expected.

## Code conventions
- Type hints everywhere in `modora` (pyright basic must pass). Public APIs get docstrings.
- **Batch first:** ORM methods take recordsets; no per-record queries inside loops. Push aggregation and JSON building to SQL (ARCHITECTURE §4.5, §8).
- **Thread-safe:** no mutable module-level state; per-DB registries; one env per request.
- The ORM API is **synchronous**. Async is only for the ASGI edge (Starlette), with ORM work run in a thread pool.
- JSON: `modora.tools.json` (orjson, or stdlib `json` on free-threaded builds). Don't import orjson directly in `modora`. Validation of external payloads: `msgspec`.
- Rust only behind a Python interface with a pure-Python fallback (ARCHITECTURE §12). Don't add Rust before P9.
- Tests mirror the code layout (`src/modora/orm/fields.py` → `tests/orm/test_fields.py`) and use plain pytest functions and fixtures.
- Line length 100; ruff decides formatting. Markdown is excluded from ruff, so keep doc examples readable by hand.
