# Modora Implementation Plan

> What was built, in short, and what comes next. The design is in [`ARCHITECTURE.md`](ARCHITECTURE.md), and what changed for users in [`CHANGELOG.md`](CHANGELOG.md).
>
> **Legend:** `- [ ]` todo · `- [~]` in progress · `- [x]` done · `- [-]` dropped (say why). Each task has an ID that commits and comments refer to (`P11.4`). A task is **done** only when its *Done when* line is true.
>
> **Clean-room rule (ARCHITECTURE §1.1):** everything is written from scratch. Don't copy code, tests, data, schema or model names from other frameworks.
>
> **Every task, unless it says otherwise:** green on SQLite and PostgreSQL; batch operations covered by `assert_query_count` contracts; new screens covered by a Playwright test; user-facing behaviour documented in `docs/`; a `CHANGELOG.md` entry.

## Now

Everything planned for 0.2 is built and `modora` 0.2.0 is on PyPI (2026-12-24). Still open:

- [~] **P15.3** Release `modora` 0.2.0 to PyPI and the container image. The package is published and the image is pushed. *Done when:* `docker pull ghcr.io/bytesraw/modora:0.2.0` works without signing in (the image has to be made public once, in the package's settings on GitHub).

The next phase is chosen from *Later* and planned here as tasks of its own.

## Done

The full text of every task, with its *Done when* line, is in the plan as released: `git show v0.2.0:PLAN.md`. The work itself is in the commits (`git log --grep 'P5.4'`; a commit may name a range, such as `P14.2-P14.4`).

### Release 0.1 (`modora` 0.1.0, 2026-11-30)

| Phase | What was built | Milestone |
|---|---|---|
| **P0** Decisions | Apache-2.0 without open-core split (P0.1), clean-room contribution policy (P0.2), names `sys.*`/`auth.*`/`org.*`/`locale.*`/`contact.*` (P0.3), many databases per server (P0.4), React 19 + TanStack client (P0.5), sync ORM in a thread pool under ASGI (P0.6), private notes (P0.7), README (P0.8). | — |
| **P1** Tooling | uv workspace (P1.1), ruff/pyright/pytest/pre-commit (P1.2), CI on Linux and Windows, 3.13/3.14/3.14t, PostgreSQL, license check (P1.3), Typer CLI (P1.4), layered config (P1.5), benchmark harness (P1.6). | — |
| **P2** ORM core | Cursor on SQLAlchemy Core (P2.1), typed fields (P2.2), models and registry with three kinds of inheritance (P2.3), env and recordsets (P2.4), cache, prefetch, flush (P2.5), CRUD and commands (P2.6), domains to SQL and `read_group` (P2.7), computed fields (P2.8), constraints and onchange (P2.9), schema sync (P2.10), access control (P2.11), query-count contracts and the A/B bench gate in CI (P2.12). | — |
| **P3** Modules | Entry-point discovery (P3.1), manifests (P3.2), install/upgrade/uninstall loader (P3.3), Python and CSV data loader (P3.4), migrations (P3.5). | — |
| **P4** `base` + shell | Framework models (P4.1) and data (P4.2), `locale` (P4.3), sequences, parameters, attachments and file store (P4.4), `db` and `module` commands (P4.5), `modora shell` (P4.6). | **M1** |
| **P5** Server | Starlette + Granian, one transaction per request (P5.1), sessions, CSRF, Argon2, API keys (P5.2), `@route` controllers (P5.3), `/rpc` (P5.4), client RPC methods (P5.5), REST + OpenAPI (P5.6), SQL-built JSON for list reads (P5.7), streamed file transfer (P5.8). | — |
| **P6** Views + client | `ui.*` views (P6.1), expression language (P6.2), view storage and inheritance (P6.3), React client (P6.4), list/form/search/kanban (P6.5), widgets (P6.6), addon widgets through the import map (P6.7), bundle in the wheel (P6.8), `base` views and `contact` app (P6.9), self-building client (P6.10), shell and profile (P6.11), readable addresses (P6.12). | **M2** |
| **P7** Services | Bus (P7.1), job queue (P7.2), cron (P7.3), Typst reports (P7.4), `mail` (P7.5), i18n (P7.6), CSV/XLSX import and export (P7.7), `modora test` (P7.8). | — |
| **P8** Reference apps | `shop` (P8.1), `shop_discount` (P8.2), order → confirm → PDF → email end to end (P8.3). P8.4 dropped: CRM (P14) is the next full app. | **M3** |
| **P9** Performance | Profiling and top-10 hot spots (P9.1), flow benchmarks (P9.2), `modora-speedups` crate (P9.3), speedups evaluated, none enabled yet (P9.4), free-threaded evaluation (P9.5), `docs/benchmarks.md` (P9.6), request-path costs: small requests 1.5–3× faster than the reference system (P9.7). | **M4** |
| **P10** Release | Docs site (P10.1), `modora scaffold` (P10.2), Docker image and production guide (P10.3), PyPI release 0.1.0 (P10.4). | **M5** |

### Release 0.2 (`modora` 0.2.0, 2026-12-24)

In the order they were built. The example addons (`shop`, `shop_discount`, `crm_shop`, `widget_example`) stay in the repository and are not published.

| Phase | What was built | Milestone |
|---|---|---|
| **P11** Platform foundations | Change tracking (P11.1), activity kinds and cadences (P11.2), inbox and mentions (P11.3), incoming email (P11.4), invitations, two-factor, passkeys, OpenID Connect, key scopes (P11.5), multi-company (P11.6), audit log (P11.7), settings (P11.8), saved searches and defaults (P11.9), custom fields without DDL (P11.10), outbox and webhooks (P11.11), automation rules (P11.12), duplicates and merge (P11.13), complete contacts (P11.14), teams and working time (P11.15), logging (P11.16). | **M6** |
| **P12** Ora, the assistant | Access hardening and the access matrix (P12.1), provider layer for three protocols (P12.2), `ai` addon with budgets (P12.3), agent loop with approvals (P12.4), tools and documents (P12.5), Ora in the client (P12.6), AI steps in automation (P12.7), MCP server (P12.8), building without code and evals (P12.9), everything the screens offer (P12.10). | **M7** |
| **P16** The glass look | Tokens and material (P16.1), component library and gallery (P16.2), field widgets (P16.3), relation widgets (P16.4), shell (P16.5), list and search (P16.6), form (P16.7), chatter (P16.8), notifications (P16.9), kanban (P16.10), Ora (P16.11), the remaining screens and the switch (P16.12). | **M11** |
| **P13** Analysis and productivity | Pivot (P13.1), graph (P13.2), calendar (P13.3), activities and inbox (P13.4), dashboards (P13.5), editable lists and batch actions (P13.6), kanban upgrades (P13.7), command palette and global search (P13.8), live collaboration (P13.9), `agenda` (P13.10), screens that remember and custom filters (P13.11), forms that follow the rights (P13.12). | **M8** |
| **P17** Discuss, team chat | Design and models (P17.1), live messages (P17.2), the app (P17.3), writing (P17.4), presence and notifications (P17.5), chat beside the work (P17.6), search, pins and Ora in rooms (P17.7), scale and retention (P17.8). | **M12** |
| **P18** Shape it from the app | Data model in Settings (P18.1), what every record can do (P18.2), actions as data (P18.3), code actions, off by default (P18.4), the studio's layer of changes (P18.5), for forms (P18.6), for lists, boards, search and menus (P18.7), export as an addon (P18.8), errors and rights of a user (P18.9). | **M13** |
| **P14** CRM, the first full app | Design and `attribution` (P14.1), core models (P14.2), stage history and gates (P14.3), the app (P14.4), capture (P14.5), assignment and response times (P14.6), follow-ups and meetings (P14.7), scoring (P14.8), forecast (P14.9), analytics (P14.10), quotations through `crm_shop` (P14.11), scale to a million deals (P14.12). | **M9** |
| **P15** Release 0.2 | Tested guides (P15.1), upgrades from 0.1 checked in CI (P15.2), the release (P15.3, see *Now*), amounts in their currency (P15.4), databases waiting for an upgrade (P15.5), browser protection (P15.6), the Modora version a module needs (P15.7), upgrade preview and renames (P15.8), edit conflicts over REST (P15.9). | **M10** |

## Later (not yet ordered)
Candidates after 0.2, each to be planned as its own phase: a customer portal and external users (and with it guests in Discuss rooms); voice and video calls in Discuss; gantt, map and hierarchy views; new models made in the studio (tables without a module); email marketing on `attribution` (lists, campaigns, consent, unsubscribe); a helpdesk app reusing teams, schedules, routes and cadences; a product catalogue with units of measure for sales and purchasing; more AI on top of P12: a module studio that drafts code addons into a git branch for a developer to review (never loaded into a running server), embeddings and semantic search (pgvector, sqlite-vec), Ora as a client of external MCP servers, voice.
