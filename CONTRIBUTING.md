# Contributing to Modora

Thanks for helping build Modora. This page covers the rules every contribution has to follow
and the everyday development workflow.

## 1. Ground rules

### 1.1 Clean-room development
Modora is an independent implementation. Everything in this repository is written from scratch.

- **Do not copy** code, tests, data files, schema definitions, model or table names, or
  documentation text from other frameworks or products, whatever their license. This applies
  to source trees you have checked out locally as well as to code you remember well.
- Re-implementing well-known *concepts and API patterns* (recordsets, domains, computed fields
  with declared dependencies, module manifests) is fine. Write the implementation, the tests
  and the wording yourself.
- Do not mention other frameworks in tracked files (code, comments, docs, commit messages).
  Modora uses its own names: `sys.*`, `auth.*`, `org.*`, `locale.*`, `contact.*`, and the
  example app `shop.*`.
- If you are unsure whether something counts as copying, ask in the pull request before
  writing it.

### 1.2 Developer Certificate of Origin (DCO)
Every commit must be signed off. By signing off you certify the
[Developer Certificate of Origin 1.1](https://developercertificate.org/): that you wrote the
change, or otherwise have the right to submit it under the project's license.

```bash
git commit -s -m "P2.4: environment and recordsets"
```

This adds a `Signed-off-by: Your Name <you@example.com>` trailer. Pull requests with unsigned
commits cannot be merged. To sign off commits you already made: `git rebase --signoff main`.

### 1.3 License
Modora is licensed under **Apache-2.0**. By contributing you agree that your contribution is
licensed under the same terms.

- Every new source file starts with an SPDX header:
  `# SPDX-License-Identifier: Apache-2.0` (Python) or `// SPDX-License-Identifier: Apache-2.0`
  (TypeScript/JavaScript).
- New dependencies must use an **OSI-approved license compatible with Apache-2.0** (MIT, BSD,
  Apache-2.0, ISC, PSF, MPL-2.0, LGPL for dynamically linked libraries, …). CI checks the
  licenses of every installed distribution (`tools/check_licenses.py`). Record notable
  dependencies in `NOTICE`.

## 2. Development setup

Requirements: [uv](https://docs.astral.sh/uv/), Python 3.13 or later (uv installs it for you),
and optionally a local PostgreSQL ≥ 14.

```bash
git clone https://github.com/BytesRaw/modora.git
cd modora
uv sync                       # creates .venv with the dev tools
uv run pre-commit install     # ruff + lockfile check on every commit
uv run pytest                 # all tests on SQLite
```

PostgreSQL tests:

```bash
export MODORA_TEST_PG_URL=postgresql://modora:modora@localhost:5432/modora_test
uv run pytest --db=pg
```

## 3. Making a change

1. Pick a task from [`PLAN.md`](PLAN.md) (they have IDs such as `P2.4`) or open an issue first
   for anything larger than a bug fix.
2. Follow [`ARCHITECTURE.md`](ARCHITECTURE.md). If the change needs a design change, update
   ARCHITECTURE.md in the same pull request and explain why.
3. Write tests. Tests mirror the source layout (`src/modora/orm/fields.py` →
   `tests/orm/test_fields.py`) and use plain pytest functions and fixtures.
4. Every DB-touching feature must pass on **both** SQLite and PostgreSQL. Use
   `assert_query_count` for batch operations so N+1 regressions fail the build.
5. Before pushing:
   ```bash
   uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest
   ```
6. Reference the task ID in the commit subject and tick the task in `PLAN.md` when its
   *Done when* line holds.

## 4. Code conventions

- Type hints everywhere; `pyright` (basic) must pass. Public APIs get docstrings.
- **Batch first:** ORM methods work on recordsets; no per-record queries inside loops.
- **SQL safety:** SQLAlchemy Core expressions or `sql()` with bind parameters only. Never build
  SQL from f-strings or `%` with values.
- **SQLAlchemy Core only**, never the SQLAlchemy ORM.
- **Thread-safe:** no mutable module-level state; one environment per request.
- `orjson` for JSON, `msgspec` for validating external payloads, `pathlib` for paths.
- Line length 100; `ruff format` decides formatting.

## 5. Releasing

The `modora` package goes to [PyPI](https://pypi.org/project/modora/) from
`.github/workflows/release.yml`, through PyPI trusted publishing (no API token).

Versions follow [Semantic Versioning](https://semver.org/).

1. Set the new version in `packages/modora/pyproject.toml` (`version`) and
   `packages/modora/src/modora/__init__.py` (`__version__`).
2. In [`CHANGELOG.md`](CHANGELOG.md), give that version its section (`## [0.1.0] - 2026-12-01`)
   with the changes since the last release, then merge it all to `main`.
3. Publish a GitHub release whose tag is that version, `v0.1.0` or `0.1.0`, with the
   changelog section as its notes.
4. The workflow builds the web client, the sdist and the wheel, checks them, installs the
   wheel in a clean environment, publishes to PyPI (environment `pypi`) and attaches the
   files to the release. It fails without publishing if the tag, the version and the
   changelog do not agree.
5. The same workflow builds the container image (`Dockerfile`), runs `docker/smoke.sh` on it,
   and pushes it for `linux/amd64` and `linux/arm64` to `ghcr.io/bytesraw/modora`, tagged
   with the version (`0.1.0`), its minor series (`0.1`) and `latest`. After the very first
   push, make the `modora` package public in the organization's package settings.

Fixes for a version that is out (`0.4.1`) go on a branch of that series, `release/0.4`, made from its tag. CI runs
there too. Steps 1 to 3 are the same, with that branch as the target of the GitHub release, and `main` takes over the
changelog section.

To check the build (and the image) without publishing, run the workflow by hand (Actions > Release > Run
workflow).

## 6. Reporting security issues

Please do not open public issues for security problems. Contact the maintainers privately
through the repository's security advisory page, and we will respond as quickly as we can.
