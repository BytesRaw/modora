# SPDX-License-Identifier: Apache-2.0
"""P10.2: `modora scaffold` writes an addon that installs and passes its own tests."""

from __future__ import annotations

import shutil
import subprocess
import tomllib
from collections.abc import Iterator
from pathlib import Path

import pytest

import modora.addons
from modora.cli.scaffold import ScaffoldError, names_for, scaffold
from modora.modules.discovery import forget_addons
from modora.modules.manifest import load_manifest


@pytest.fixture
def forget_library() -> Iterator[None]:
    path = list(modora.addons.__path__)
    forget_addons(["library"])
    yield
    modora.addons.__path__[:] = path  # type: ignore[index]
    forget_addons(["library"])


def test_names():
    names = names_for("library", model="library.book_copy")
    assert (names.model_class, names.model_file, names.model_ref) == (
        "LibraryBookCopy", "book_copy", "library_book_copy"
    )  # fmt: skip
    assert (names.model_label, names.model_plural, names.path) == (
        "Book copy", "Book copies", "library-book-copies"
    )  # fmt: skip
    assert names_for("shop", model="shop.box").model_plural == "Boxes"
    assert (names.title, names.package) == ("Library", "modora-library")
    assert names_for("my_app").model == "my_app.item"
    assert names_for("my_app").title == "My App"
    for module in ("Library", "1lib", "lib-x", "class", ""):
        with pytest.raises(ScaffoldError, match="invalid module name"):
            names_for(module)
    for model in ("library", "Library.Book", "library..book", "library.book."):
        with pytest.raises(ScaffoldError, match="invalid model name"):
            names_for("library", model=model)


def test_scaffold_refuses_existing_folders_and_installed_names(tmp_path: Path):
    (tmp_path / "library").mkdir()
    with pytest.raises(ScaffoldError, match="exists already"):
        scaffold(tmp_path, names_for("library"))
    with pytest.raises(ScaffoldError, match="installed already"):
        scaffold(tmp_path, names_for("contact"))  # a built-in addon


def test_scaffolded_addon_installs_and_passes_its_tests(cli, db_urls, tmp_path, forget_library):
    result = cli("scaffold", "library", "addons", "--model", "library.book", "--title", "Books")
    assert "created addons/library" in result.output.replace("\\", "/")
    addon = tmp_path / "addons" / "library"
    files = sorted(p.relative_to(addon).as_posix() for p in addon.rglob("*") if p.is_file())
    assert files == [
        "README.md", "__init__.py", "__manifest__.py", "data/menus.py", "models/__init__.py",
        "models/book.py", "pyproject.toml", "security/sys.access.csv", "tests/__init__.py",
        "tests/test_book.py",
    ]  # fmt: skip
    manifest = load_manifest(addon)
    assert manifest.title == "Books"
    project = tomllib.loads((addon / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["name"] == "modora-library"
    assert project["project"]["entry-points"]["modora.addons"] == {
        "library": "modora.addons.library"
    }
    assert "class LibraryBook(models.Model):" in (addon / "models/book.py").read_text()
    assert cli("scaffold", "library", "addons", ok=False).exit_code == 1  # exists already

    url = db_urls("library")
    tested = cli("test", "-d", url, "--addons-path", "addons", "--tags", "/library")
    assert "Ran 5 tests" in tested.output  # the generated tests, all passing (exit code 0)
    # installed with its menus: the app opens its action
    shell = cli("shell", "-d", url, "--addons-path", "addons", input=(
        "menu = env.ref('library.menu_book')\n"
        "print('ACTION', menu.action_id.res_model, env['library.book'].search_count([]))\n"
    ))  # fmt: skip
    assert "ACTION library.book 0" in shell.output


def test_scaffolded_code_is_clean(tmp_path: Path):
    ruff = shutil.which("ruff")
    if ruff is None:
        pytest.skip("ruff is not installed")
    scaffold(tmp_path, names_for("library", model="library.book"))
    folder = str(tmp_path / "library")
    for args in (["check", "--no-cache", folder], ["format", "--check", "--no-cache", folder]):
        done = subprocess.run([ruff, *args], capture_output=True, text=True, check=False)
        assert done.returncode == 0, done.stdout + done.stderr
