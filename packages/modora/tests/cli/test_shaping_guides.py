# SPDX-License-Identifier: Apache-2.0
"""P18.9: the examples of the guides on shaping Modora from the client
(``docs/guide/shaping.md``) and on modules people customize (``docs/guide/customizable.md``)
do what the guides say."""

from __future__ import annotations

import re
import shlex
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import modora.addons
from modora.data import Format, Ref
from modora.modules import Loader
from modora.modules.discovery import forget_addons
from modora.tools import scripts

GUIDES = Path(__file__).parents[4] / "docs/guide"
BLOCK = re.compile(r"^```(\w+)\n(.*?)^```$", re.MULTILINE | re.DOTALL)

pytestmark = pytest.mark.skipif(not GUIDES.exists(), reason="needs the repository's docs folder")


def blocks(guide: str) -> dict[str, str]:
    """The examples of a guide by their first line, a comment without its ``# ``."""
    found = {}
    for _language, text in BLOCK.findall((GUIDES / guide).read_text(encoding="utf-8")):
        first, _, rest = text.partition("\n")
        found[first.removeprefix("# ")] = rest if first.startswith("# ") else text
    return found


@pytest.fixture
def forget() -> Iterator[None]:
    path = list(modora.addons.__path__)
    yield
    modora.addons.__path__[:] = path  # type: ignore[index]
    forget_addons(["desk", "our_customizations"])


def test_a_module_people_customize(database, tmp_path: Path, forget) -> None:
    found = blocks("customizable.md")
    addon = tmp_path / "addons/desk"
    for name in ("__manifest__.py", "__init__.py", "security/sys.access.csv", "models.py"):
        (addon / name).parent.mkdir(parents=True, exist_ok=True)
        (addon / name).write_text(found[f"desk/{name}"], encoding="utf-8")

    def loader() -> Loader:
        return Loader(database, addons_path=[tmp_path / "addons"], data_dir=tmp_path / "data")

    first = loader()
    first.init()
    with first.install(["desk", "studio"]).environment() as env:
        exec(found["customize"], {"env": env})
    forget_addons(["desk"])
    (addon / "models.py").write_text(found["desk 0.2.0/models.py"], encoding="utf-8")
    manifest = found["desk/__manifest__.py"].replace("0.1.0", "0.2.0")
    (addon / "__manifest__.py").write_text(manifest, encoding="utf-8")
    with loader().upgrade(["desk"]).environment() as env:
        exec(found["after the upgrade"], {"env": env})
        assert env["mail.inbox"].search([]) if "mail.inbox" in env.registry else True


def test_a_condition_with_a_reference() -> None:
    [text] = [one for one in blocks("customizable.md").values() if "Format(" in one]
    made: Any = eval(text.strip().splitlines()[-1], {"Format": Format, "Ref": Ref})
    assert made.values == [Ref("contact.industry_energy")]


def test_the_script(install_modules) -> None:
    [code] = [one for one in blocks("shaping.md").values() if "UserError(" in one]
    with install_modules("contact") as registry, registry.environment() as env:
        assert scripts.check(code) == []
        contacts = env["contact.contact"].create([
            {"name": "Silent"}, {"name": "Reachable", "email": "r@example.com"},
        ])  # fmt: skip
        said: list[str] = []
        names = {"records": contacts, "env": env, "UserError": ValueError,
                 "log": lambda *parts: said.append(" ".join(map(str, parts)))}  # fmt: skip
        exec(code, names)
        assert said == ["1 contacts archived"]
        assert contacts.mapped("active") == [False, True]
        with pytest.raises(ValueError, match="Choose contacts"):
            exec(code, {**names, "records": contacts[1]})


def test_export_and_install(cli, db_urls, tmp_path: Path, forget) -> None:
    [commands] = [one for one in blocks("shaping.md").values() if "studio export" in one]
    urls = {"test": db_urls("test"), "production": db_urls("production")}
    for url in urls.values():
        cli("db", "init", "-d", url)
    cli("module", "install", "contact", "studio", "-d", urls["test"])
    loader = Loader(urls["test"], data_dir=tmp_path / "data")
    with loader.registry().environment() as env:
        env["studio.customization"].apply("contact.contact", "form", [
            {"op": "remove", "item": {"tag": "field", "name": "website"}}])  # fmt: skip
    loader.database.dispose()
    for line in commands.splitlines():
        words = [urls.get(word, word) for word in shlex.split(line)]
        assert words.pop(0) == "modora"
        output = cli(*words).output
        if words[0] == "studio":
            assert "created" in output and "(1 views)" in output
    refused = cli("studio", "export", "more", "-d", urls["production"], ok=False)
    assert refused.exit_code and "studio is not installed" in refused.output
    assert "our_customizations" in cli("module", "list", "-d", urls["production"], "--installed").output  # fmt: skip
