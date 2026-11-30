# Changelog

All notable changes to the `modora` package. Versions follow
[Semantic Versioning](https://semver.org/); before 1.0, a minor version (0.x.0) may change
public APIs and a patch version (0.x.y) only fixes bugs.

## [0.1.0] - 2026-11-30

First public release: the framework and its built-in addons in one package.

### Added
- **ORM:** models declared as Python classes (`_name`, `_inherit`, `_inherits`, abstract and
  transient models), recordsets, the environment (`sudo`, `with_user`, `with_context`,
  `with_company`), a transaction cache with batch prefetch and buffered writes, CRUD with
  `Command`, domains compiled to SQL, `read_group`, computed, related and inverse fields with
  `@api.depends`, constraints, onchange, schema sync and access control (operations,
  record domains and field groups).
- **Module system:** manifests, dependencies, discovery through the `modora.addons` entry
  point and `--addons-path`, install, upgrade and uninstall with migration scripts, data
  files in Python and CSV, demo data.
- **Built-in addons:** `base`, `locale`, `contact`, `mail` and `web` (the React client, shipped
  prebuilt in the wheel).
- **HTTP server:** Granian and Starlette, sessions, RPC, a REST API with OpenAPI, API keys,
  file downloads and uploads, several databases on one server.
- **Views** defined in Python (`ui.*`), rendered by the web client.
- **Platform services:** background jobs, cron, PDF reports with Typst (`@report` methods),
  email, translations, the notification bus, import and export (CSV, XLSX).
- **Command line:** `modora db`, `module`, `shell`, `run`, `jobs`, `test`, `i18n`, `web` and
  `config`.
- **Databases:** PostgreSQL in production, SQLite for development and tests.

[0.1.0]: https://github.com/BytesRaw/modora/releases/tag/v0.1.0
