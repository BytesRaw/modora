# SPDX-License-Identifier: Apache-2.0
"""P12.9: the addon of the addon-author guide (``docs/guide/addon-authors.md``) is what the guide
says: scaffolded, replaced file by file, installed, and its tests pass."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

import modora.addons
from modora.modules.discovery import forget_addons

GUIDE = Path(__file__).parents[4] / "docs/guide/addon-authors.md"
#: A fenced block that starts with the path of a file of the example (``# visits/…``).
_FILE = re.compile(r"^```\w+\n# (visits/\S+)\n(.*?)^```$", re.MULTILINE | re.DOTALL)


@pytest.fixture
def forget_visits() -> Iterator[None]:
    path = list(modora.addons.__path__)
    yield
    modora.addons.__path__[:] = path  # type: ignore[index]
    forget_addons(["visits"])


@pytest.mark.skipif(not GUIDE.exists(), reason="needs the repository's docs folder")
def test_the_guides_addon_works(cli, db_urls, tmp_path, forget_visits):
    files = dict(_FILE.findall(GUIDE.read_text(encoding="utf-8")))
    assert sorted(files) == [
        "visits/__manifest__.py", "visits/models/__init__.py", "visits/models/contact.py",
        "visits/models/visit.py", "visits/security/sys.access.csv", "visits/tests/test_visit.py",
    ]  # fmt: skip
    cli("scaffold", "visits", "--model", "visits.visit")
    for name, content in files.items():
        target = tmp_path / "addons" / name
        assert target.exists() or target.name == "contact.py"  # the skeleton's own files
        target.write_text(content, encoding="utf-8")

    url = db_urls("visits")
    addons = ("--addons-path", "addons")
    tested = cli("test", "-d", url, *addons, "--tags", "/visits")
    assert "Ran 4 tests" in tested.output  # all passing (exit code 0)
    added = json.loads(cli("introspect", "-d", url, *addons, "--addon", "visits").output)
    assert sorted(added["models"]) == ["contact.contact", "visits.visit"]
    [done] = [m for m in added["models"]["visits.visit"]["methods"] if m["name"] == "action_done"]
    assert done["public"] and done["tool"] == {"confirm": True}
    form = json.loads(cli("introspect", "-d", url, *addons, "-m", "contact.contact",
                          "--arch").output)  # fmt: skip
    [arch] = [v["arch"] for v in form["models"]["contact.contact"]["views"]
              if v["type"] == "form" and v.get("arch")]  # fmt: skip
    names = {(n["tag"], n["attrs"].get("name")) for n in _nodes(arch)}
    assert {("group", "channels"), ("page", "contacts"), ("page", "visits")} <= names


def _nodes(node):
    yield node
    for child in node.get("children") or []:
        if isinstance(child, dict):
            yield from _nodes(child)
