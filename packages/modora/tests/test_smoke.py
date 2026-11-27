# SPDX-License-Identifier: Apache-2.0
import sqlite3

import pytest

import modora


def test_version() -> None:
    assert modora.__version__


def test_db_url_fixture(db_url: str) -> None:
    assert db_url.startswith(("sqlite://", "postgresql"))


def test_sqlite_version() -> None:
    # ARCHITECTURE §4.11: SQLite >= 3.45 (JSON functions, RETURNING, strict tables)
    assert sqlite3.sqlite_version_info >= (3, 45)


@pytest.mark.pg
def test_pg_marker_is_skipped_without_url(pg_url: str) -> None:
    assert pg_url.startswith("postgresql")
