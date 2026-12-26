# SPDX-License-Identifier: Apache-2.0
"""The pytest plugin imports the test files of an addon folder under the addon's package name."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import event

pytestmark = pytest.mark.slow  # runs pytest in a subprocess

TEST_SOURCE = """
import sys

import modora.addons.flatty as addon
from .. import MARKER
from . import SETUP_CALLS


def test_named_after_the_addon():
    assert __name__ == "modora.addons.flatty.tests.test_names"
    assert MARKER is addon.MARKER
    assert sorted(n for n in sys.modules if n.split(".")[0] == "flatty") == []
    assert SETUP_CALLS == ["modora.addons.flatty.tests"]  # the package's setup_module ran
"""


def _write_addon(pytester: pytest.Pytester, folder: str) -> None:
    pytester.makepyfile(
        **{
            f"{folder}/flatty/__manifest__": "{'name': 'Flatty'}",
            f"{folder}/flatty/__init__": "MARKER = object()",
            f"{folder}/flatty/tests/__init__": (
                "SETUP_CALLS = []\n\n\ndef setup_module(module):\n"
                "    SETUP_CALLS.append(module.__name__)\n"
            ),
            f"{folder}/flatty/tests/test_names": TEST_SOURCE,
        }
    )


def _run(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, addons_path: str):
    monkeypatch.setenv("MODORA_ADDONS_PATH", addons_path)
    monkeypatch.delenv("MODORA_CONFIG", raising=False)
    return pytester.runpytest_subprocess(
        "-p", "modora.tests.fixtures", "-p", "no:cacheprovider", "--import-mode=importlib"
    )  # fmt: skip


def test_flat_addon_tests_import_as_the_addon(pytester, monkeypatch):
    _write_addon(pytester, "addons")
    result = _run(pytester, monkeypatch, str(pytester.path / "addons"))
    result.assert_outcomes(passed=1)


def test_addon_outside_the_addons_path(pytester, monkeypatch):
    _write_addon(pytester, "addons")
    _write_addon(pytester, "elsewhere")
    result = _run(pytester, monkeypatch, str(pytester.path / "addons"))
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*elsewhere*belongs to the addon modora.addons.flatty*"])


def test_install_modules_uses_the_configured_addons_path(pytester, monkeypatch):
    """`install_modules` finds addons of MODORA_ADDONS_PATH, like the TransactionCase path."""
    _write_addon(pytester, "addons")
    pytester.makepyfile(
        test_install=(
            "def test_install(install_modules):\n"
            "    with install_modules('flatty') as registry:\n"
            "        assert 'flatty' in registry.modules\n"
        )
    )
    monkeypatch.setenv("MODORA_ADDONS_PATH", str(pytester.path / "addons"))
    monkeypatch.delenv("MODORA_CONFIG", raising=False)
    result = pytester.runpytest_subprocess(
        "-p", "modora.tests.fixtures", "-p", "no:cacheprovider", "--import-mode=importlib",
        "test_install.py",
    )  # fmt: skip
    result.assert_outcomes(passed=1)


@pytest.mark.pg
def test_a_schema_is_dropped_a_few_tables_at_a_time(pg_url):
    """All its tables in one transaction hold more locks than several test processes have."""
    from modora.db import Database
    from modora.tests.fixtures import drop_schema
    from modora.tools import sql

    schema = f"t_{uuid.uuid4().hex[:16]}"
    database = Database(pg_url)
    dropped: list[int] = []

    @event.listens_for(database.engine, "before_cursor_execute")
    def count(_conn, _cursor, statement, *_):
        if statement.startswith("DROP TABLE"):
            dropped.append(statement.count(f"{schema}."))

    try:
        with database.cursor() as cr:
            cr.execute(sql(f"CREATE SCHEMA {schema}"))
            for n in range(7):  # each refers to the one before
                refers = f", up int REFERENCES {schema}.t{n - 1}" if n else ""
                cr.execute(sql(f"CREATE TABLE {schema}.t{n} (id int PRIMARY KEY{refers})"))
        drop_schema(database, schema, at_once=3)
        assert dropped == [3, 3, 1]
        with database.cursor() as cr:
            found = sql("SELECT count(*) FROM pg_namespace WHERE nspname = :schema")
            assert cr.execute(found, {"schema": schema}).scalar() == 0
    finally:
        database.dispose()
