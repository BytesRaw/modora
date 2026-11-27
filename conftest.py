# SPDX-License-Identifier: Apache-2.0
"""Shared pytest configuration for the whole workspace.

Database selection for tests:
  * default: a fresh SQLite file per test session (in pytest's tmp dir)
  * ``--db=pg`` or ``MODORA_TEST_DB=pg``: run DB tests against PostgreSQL
  * PostgreSQL URL comes from ``MODORA_TEST_PG_URL``
    (e.g. ``postgresql://modora:modora@localhost:5432/modora_test``)

Tests marked ``@pytest.mark.pg`` are skipped unless ``MODORA_TEST_PG_URL`` is set.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

PG_URL_ENV = "MODORA_TEST_PG_URL"
DB_KIND_ENV = "MODORA_TEST_DB"


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--db",
        choices=("sqlite", "pg"),
        default=os.environ.get(DB_KIND_ENV, "sqlite"),
        help=f"database backend for DB tests (default: ${DB_KIND_ENV} or sqlite)",
    )


def pytest_configure(config: pytest.Config) -> None:
    if config.getoption("--db") == "pg" and not os.environ.get(PG_URL_ENV):
        raise pytest.UsageError(f"--db=pg requires {PG_URL_ENV} to be set")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    has_pg = bool(os.environ.get(PG_URL_ENV))
    on_pg = config.getoption("--db") == "pg"
    skip_pg = pytest.mark.skip(reason=f"PostgreSQL not configured (set {PG_URL_ENV})")
    skip_sqlite_only = pytest.mark.skip(reason="SQLite-only test, running on PostgreSQL")
    for item in items:
        if "pg" in item.keywords and not has_pg:
            item.add_marker(skip_pg)
        if "sqlite_only" in item.keywords and on_pg:
            item.add_marker(skip_sqlite_only)


@pytest.fixture(scope="session")
def db_kind(pytestconfig: pytest.Config) -> str:
    """``"sqlite"`` or ``"pg"``: the backend this test session runs against."""
    return pytestconfig.getoption("--db")


@pytest.fixture(scope="session")
def pg_url() -> str:
    url = os.environ.get(PG_URL_ENV)
    if not url:
        pytest.skip(f"PostgreSQL not configured (set {PG_URL_ENV})")
    return url


@pytest.fixture(scope="session")
def db_url(db_kind: str, tmp_path_factory: pytest.TempPathFactory) -> str:
    """Database URL for the session's backend. SQLite uses a throw-away file."""
    if db_kind == "pg":
        return os.environ[PG_URL_ENV]
    path: Path = tmp_path_factory.mktemp("db") / "modora_test.db"
    return f"sqlite:///{path.as_posix()}"
