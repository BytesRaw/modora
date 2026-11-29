# SPDX-License-Identifier: Apache-2.0
"""P7.8: ``TransactionCase``, ``tagged``, tag selection and ``modora test``."""

from __future__ import annotations

import io
import textwrap
from pathlib import Path

import pytest
from typer.testing import CliRunner

import modora.addons
from modora.modules.discovery import forget_addons
from modora.tests.case import addon_of
from modora.tests.runner import parse_tags, run_tests, selected_tests

ADDON = {
    "__manifest__.py": """\
        {"name": "Case test", "version": "0.1.0", "depends": ["base"],
         "data": ["security/sys.access.csv"]}
    """,
    "__init__.py": "from . import models\n",
    "models.py": """\
        from modora import fields, models


        class Thing(models.Model):
            _name = "case.thing"
            _description = "Thing"
            name = fields.Char()
    """,
    "security/sys.access.csv": """\
        id,name,model,group_id,operations,domain
        access_thing,Things,case.thing,base.group_user,crud,
    """,
    "tests/__init__.py": "",
    "tests/test_things.py": """\
        from modora.tests import TransactionCase, tagged


        class TestThings(TransactionCase):
            @classmethod
            def setUpClass(cls):
                super().setUpClass()
                cls.thing = cls.env["case.thing"].create({"name": "shared"})

            def test_a_changes(self):
                self.thing.name = "changed"
                self.env["case.thing"].create({"name": "more"})
                self.assertEqual(self.env["case.thing"].search_count([]), 2)

            def test_b_sees_the_class_records_only(self):
                self.assertEqual(self.thing.name, "shared")
                self.assertEqual(self.env["case.thing"].search_count([]), 1)
                self.assertEqual(self.ref("base.user_admin").login, "admin")

            def test_query_count(self):
                with self.assertQueryCount(1):
                    self.env["case.thing"].search([])


        @tagged("slow")
        class TestSlow(TransactionCase):
            def test_slow(self):
                self.assertTrue(self.registry)


        @tagged("-standard", "manual")
        class TestManual(TransactionCase):
            def test_fails(self):
                self.fail("runs only when asked for")
    """,
}


@pytest.fixture(scope="module")
def addons(tmp_path_factory):
    folder: Path = tmp_path_factory.mktemp("case_addons")
    for relative, content in ADDON.items():
        target = folder / "casetest" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(textwrap.dedent(content), encoding="utf-8")
    path = list(modora.addons.__path__)
    yield folder
    modora.addons.__path__[:] = path  # type: ignore[index]
    forget_addons(["casetest"])


@pytest.fixture(scope="module")
def registry(install_modules, addons):
    with install_modules("casetest", with_demo=True, addons_path=[addons]) as registry:
        yield registry


def _names(tests):
    return sorted(f"{type(t).__name__}.{t._testMethodName}" for t in tests)


def test_tag_specs():
    [spec] = parse_tags("-slow/shop:TestOrder.test_total")
    assert (spec.negative, spec.tag, spec.module, spec.cls, spec.method) == (
        True, "slow", "shop", "TestOrder", "test_total",
    )  # fmt: skip
    assert [(s.tag, s.module) for s in parse_tags("/a, b ,")] == [("standard", "a"), ("b", None)]

    class Fake:
        __module__ = "addons.shop.modora.addons.shop.tests.test_x"

    assert addon_of(Fake) == "shop"


def test_selection(registry):
    modules = registry.modules
    standard = _names(selected_tests(modules, None))
    assert standard == ["TestSlow.test_slow", "TestThings.test_a_changes",
                        "TestThings.test_b_sees_the_class_records_only",
                        "TestThings.test_query_count"]  # fmt: skip
    assert _names(selected_tests(modules, "/casetest,-slow")) == standard[1:]
    assert _names(selected_tests(modules, "slow")) == ["TestSlow.test_slow"]
    assert _names(selected_tests(modules, "manual")) == ["TestManual.test_fails"]
    assert _names(selected_tests(modules, "/casetest:TestThings.test_query_count")) == [
        "TestThings.test_query_count"
    ]
    assert selected_tests(modules, "/base") == []


def test_run_tests_isolates_each_test(registry):
    stream = io.StringIO()
    result = run_tests(registry, "/casetest", stream=stream)
    assert result.testsRun == 4 and result.wasSuccessful(), stream.getvalue()
    failing = run_tests(registry, "manual", stream=io.StringIO())
    assert failing.testsRun == 1 and len(failing.failures) == 1
    with registry.environment() as env:
        assert env["case.thing"].search_count([]) == 0  # everything was rolled back


def test_test_command(addons, tmp_path):
    from modora.cli import app

    url = f"sqlite:///{(tmp_path / 'cmd.db').as_posix()}"
    runner = CliRunner()
    common = ["test", "-d", url, "--addons-path", str(addons)]
    result = runner.invoke(
        app, [*common, "--tags", "/casetest"], env={"MODORA_DATA_DIR": str(tmp_path)}
    )
    assert result.exit_code == 0, result.output
    result = runner.invoke(app, [*common, "--tags", "/casetest,manual"], env={})
    assert result.exit_code == 1


def test_pytest_provider_installs_the_addon(addons, monkeypatch, db_kind):
    from modora.tests.fixtures import _AddonDatabases

    monkeypatch.setenv("MODORA_ADDONS_PATH", str(addons))
    databases = _AddonDatabases(db_kind)
    try:
        registry = databases.get("casetest")
        assert "case.thing" in registry and databases.get("casetest") is registry
    finally:
        databases.close()
