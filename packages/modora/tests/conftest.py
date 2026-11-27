# SPDX-License-Identifier: Apache-2.0
"""Fixtures for the core test suite.

``database`` gives every test its own empty database: a fresh SQLite file, or on PostgreSQL a
fresh schema in the test database (dropped afterwards), so tests can run in parallel.
``new_database`` is the same as a context manager, for module-scoped fixtures.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path

import pytest

from modora.db import Database
from modora.tools import sql

DatabaseFactory = Callable[[], AbstractContextManager[Database]]


@pytest.fixture(scope="session")
def new_database(
    db_kind: str, db_url: str, tmp_path_factory: pytest.TempPathFactory
) -> DatabaseFactory:
    @contextmanager
    def factory() -> Iterator[Database]:
        if db_kind == "pg":
            schema = f"t_{uuid.uuid4().hex[:16]}"
            admin = Database(db_url)
            with admin.cursor() as cr:
                cr.execute(sql(f"CREATE SCHEMA {schema}"))
            db = Database(db_url, schema=schema)
            try:
                yield db
            finally:
                db.dispose()
                with admin.cursor() as cr:
                    cr.execute(sql(f"DROP SCHEMA {schema} CASCADE"))
                admin.dispose()
        else:
            path: Path = tmp_path_factory.mktemp("db") / "test.db"
            db = Database(f"sqlite:///{path.as_posix()}")
            try:
                yield db
            finally:
                db.dispose()

    return factory


@pytest.fixture
def database(new_database: DatabaseFactory) -> Iterator[Database]:
    with new_database() as db:
        yield db
