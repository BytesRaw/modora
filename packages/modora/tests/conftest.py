# SPDX-License-Identifier: Apache-2.0
"""Fixtures for the core test suite.

``database`` gives every test its own empty database: a fresh SQLite file, or on PostgreSQL a
fresh schema in the test database (dropped afterwards), so tests can run in parallel.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from modora.db import Database
from modora.tools import sql


@pytest.fixture
def database(db_kind: str, db_url: str, tmp_path: Path) -> Iterator[Database]:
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
        db = Database(f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
        try:
            yield db
        finally:
            db.dispose()
