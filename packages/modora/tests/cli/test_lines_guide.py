# SPDX-License-Identifier: Apache-2.0
"""P19.6: the module and the examples of the guide on lines (``docs/guide/lines.md``) do what the
guide says."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

import pytest

import modora.addons
from modora.modules import Loader
from modora.modules.discovery import forget_addons

GUIDE = Path(__file__).parents[4] / "docs/guide/lines.md"
BLOCK = re.compile(r"^```\w+\n# ([^\n]+)\n(.*?)^```$", re.MULTILINE | re.DOTALL)

pytestmark = pytest.mark.skipif(not GUIDE.exists(), reason="needs the repository's docs folder")


@pytest.fixture
def forget_rental() -> Iterator[None]:
    path = list(modora.addons.__path__)
    yield
    modora.addons.__path__[:] = path  # type: ignore[index]
    forget_addons(["rental"])


def test_the_guides_module_and_examples(database, tmp_path: Path, forget_rental) -> None:
    found = dict(BLOCK.findall(GUIDE.read_text(encoding="utf-8")))
    files = [name for name in found if name.startswith("rental/")]
    assert len(files) == 4
    for name in files:
        target = tmp_path / "addons" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(found[name], encoding="utf-8")
    loader = Loader(database, addons_path=[tmp_path / "addons"], data_dir=tmp_path / "data")
    loader.init()
    with loader.install(["rental"]).environment() as env:
        names = {"env": env}
        exec(found["ask what a change brings"], names)
        exec(found["read the first lines, and totals of all"], names)

        # the form shows the lines both ways, and a line opens in its own form
        views = env["rental.agreement"].get_views([[None, "form"]])
        [lines] = [node for node in _nodes(views["views"]["form"]["arch"])
                   if node["attrs"].get("name") == "line_ids"]  # fmt: skip
        assert lines["attrs"]["mode"] == "list,kanban"
        assert [child["tag"] for child in lines["children"]] == ["list", "kanban"]
        shown = [node["attrs"].get("name") for arch in views["subviews"].values()
                 for node in _nodes(arch.get("arch", arch))]  # fmt: skip
        assert "return_ids" in shown

        # a line with its returns is saved with the agreement, and goes with it
        agreement = env["rental.agreement"].create({"name": "Site", "line_ids": [
            ("create", 0, {"item": "Saw", "rate": 5.0, "return_ids": [("create", 0, {})]})]})  # fmt: skip
        assert agreement.line_ids.return_ids.date
        agreement.unlink()
        assert not env["rental.return"].search([])


def _nodes(node):
    yield node
    for child in node.get("children", ()):
        if isinstance(child, dict):
            yield from _nodes(child)
