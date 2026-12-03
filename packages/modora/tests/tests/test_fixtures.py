# SPDX-License-Identifier: Apache-2.0
"""The pytest plugin imports the test files of an addon folder under the addon's package name."""

from __future__ import annotations

import pytest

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
