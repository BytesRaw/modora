# SPDX-License-Identifier: Apache-2.0
"""Fixtures for module-system tests: addons written into temporary folders.

``write_addon(name, manifest, files)`` creates ``<addons_dir>/<name>/`` with a manifest and
source files. Addon modules imported during a test are forgotten afterwards, and the
``modora.addons`` package path is restored, so tests can reuse addon names.
"""

from __future__ import annotations

import sys
import textwrap
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa

import modora.addons
from modora.db import Database
from modora.modules import Loader
from modora.modules.discovery import forget_addons

WriteAddon = Callable[..., Path]


@pytest.fixture(autouse=True)
def isolate_addons() -> Iterator[None]:
    path = list(modora.addons.__path__)
    before = {name: module for name, module in sys.modules.items()
              if name.startswith("modora.addons.")}  # fmt: skip
    yield
    modora.addons.__path__[:] = path  # type: ignore[index]
    changed = {
        name.split(".")[2]
        for name, module in sys.modules.items()
        if name.startswith("modora.addons.") and before.get(name) is not module
    } - {"base"}
    forget_addons(sorted(changed))
    # an addon of a test may have the name of a built-in one, which others have loaded
    for name, module in before.items():
        if name.split(".")[2] in changed:
            sys.modules[name] = module
            parent, _, child = name.rpartition(".")
            if parent in sys.modules:
                setattr(sys.modules[parent], child, module)


@pytest.fixture
def addons_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "addons"
    folder.mkdir()
    return folder


@pytest.fixture
def write_addon(addons_dir: Path) -> WriteAddon:
    def write(
        name: str,
        manifest: dict[str, Any] | None = None,
        files: dict[str, str] | None = None,
        *,
        folder: Path | None = None,
    ) -> Path:
        root = (folder or addons_dir) / name
        root.mkdir(parents=True, exist_ok=True)
        manifest = {"name": name.title(), "version": "0.1.0", **(manifest or {})}
        (root / "__manifest__.py").write_text(repr(manifest) + "\n", encoding="utf-8")
        files = dict(files or {})
        files.setdefault("__init__.py", "")
        for relative, content in files.items():
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(textwrap.dedent(content).lstrip(), encoding="utf-8")
        forget_addons([name])
        return root

    return write


@pytest.fixture
def make_loader(database: Database, addons_dir: Path, tmp_path: Path) -> Callable[..., Loader]:
    """A loader on the test's own database, searching ``addons_dir`` first."""

    def make(**kwargs: Any) -> Loader:
        kwargs.setdefault("addons_path", [addons_dir])
        kwargs.setdefault("data_dir", tmp_path / "data")
        return Loader(database, **kwargs)

    return make


@pytest.fixture
def other_loader(new_database: Any, tmp_path: Path) -> Iterator[Callable[..., Loader]]:
    """A loader on another, empty database, searching the folder it is given."""
    with new_database() as database:

        def make(*folders: Path) -> Loader:
            return Loader(database, addons_path=list(folders), data_dir=tmp_path / "other")

        yield make


@pytest.fixture
def table_names(database: Database) -> Callable[[], set[str]]:
    def names() -> set[str]:
        with database.engine.connect() as conn:
            return set(sa.inspect(conn).get_table_names())

    return names


@pytest.fixture
def column_names(database: Database) -> Callable[[str], set[str]]:
    def names(table: str) -> set[str]:
        with database.engine.connect() as conn:
            return {column["name"] for column in sa.inspect(conn).get_columns(table)}

    return names
