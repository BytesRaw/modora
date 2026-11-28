# SPDX-License-Identifier: Apache-2.0
"""Finding addons and importing them as ``modora.addons.<name>``.

Addons come from two places:

* **entry points** of the ``modora.addons`` group, declared by installed distributions
  (``shop = "modora.addons.shop"``); the wheel puts the code in ``modora/addons/shop/``;
* **addons-path folders** (``--addons-path``), each holding addon folders directly, for
  development from a source checkout.

Both end up in the ``modora.addons`` package path, so ``import modora.addons.shop`` works
either way. An addons-path folder takes precedence over an installed addon of the same name.
"""

from __future__ import annotations

import importlib
import importlib.metadata
import importlib.util
import logging
import sys
import threading
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Literal

from modora.modules.manifest import MANIFEST_FILE, Manifest, load_manifest
from modora.orm.models import AbstractModel, BaseModel, Model, TransientModel

__all__ = [
    "ENTRY_POINT_GROUP",
    "Addon",
    "ModuleError",
    "controller_definitions",
    "discover",
    "forget_addons",
    "import_addon",
    "model_definitions",
    "resolve_order",
    "setup_addons_path",
]

ENTRY_POINT_GROUP = "modora.addons"
_PREFIX = "modora.addons."
_BASE_CLASSES = frozenset({BaseModel, Model, AbstractModel, TransientModel})
_path_lock = threading.Lock()
_logger = logging.getLogger(__name__)


class ModuleError(RuntimeError):
    """A module cannot be found, ordered, installed or removed."""


@dataclass(frozen=True, slots=True)
class Addon:
    """An addon found on this system."""

    name: str
    path: Path
    manifest: Manifest
    origin: Literal["entry point", "addons path"]


def _namespace() -> list[str]:
    import modora.addons

    return modora.addons.__path__  # type: ignore[return-value]


def setup_addons_path(addons_path: Iterable[str | Path] = ()) -> list[Path]:
    """Make addons importable as ``modora.addons.<name>``; returns the addons-path folders.

    ``addons_path`` folders are put first in the package path. ``modora/addons`` folders found
    on ``sys.path`` (editable installs of addon distributions) are appended.
    """
    folders = []
    for entry in addons_path:
        folder = Path(entry).resolve()
        if not folder.is_dir():
            raise ModuleError(f"addons path {entry!s} is not a folder")
        folders.append(folder)
    with _path_lock:
        path = _namespace()
        known = {str(Path(p).resolve()) for p in path}
        for folder in reversed(folders):
            if str(folder) in known:
                path.remove(next(p for p in path if Path(p).resolve() == folder))
            path.insert(0, str(folder))
        known = {str(Path(p).resolve()) for p in path}
        for entry in sys.path:
            candidate = Path(entry or ".") / "modora" / "addons"
            if candidate.is_dir() and str(candidate.resolve()) not in known:
                path.append(str(candidate))
                known.add(str(candidate.resolve()))
    importlib.invalidate_caches()
    return folders


def _addon_folders(folder: Path) -> Iterable[Path]:
    try:
        children = sorted(folder.iterdir())
    except OSError:
        return []
    return [child for child in children if (child / MANIFEST_FILE).is_file()]


def discover(addons_path: Iterable[str | Path] = ()) -> dict[str, Addon]:
    """All addons available: addons-path folders first, then entry points (sorted by name)."""
    folders = setup_addons_path(addons_path)
    found: dict[str, Addon] = {}
    for folder in folders:
        for child in _addon_folders(folder):
            if child.name not in found:
                found[child.name] = Addon(child.name, child, load_manifest(child), "addons path")
    for entry_point in importlib.metadata.entry_points(group=ENTRY_POINT_GROUP):
        name = entry_point.name
        if name in found:
            continue
        if entry_point.value != _PREFIX + name:
            raise ModuleError(
                f"entry point {name} = {entry_point.value!r}: addons must be the package "
                f"{_PREFIX}{name}"
            )
        spec = importlib.util.find_spec(entry_point.value)
        locations = list(spec.submodule_search_locations or []) if spec else []
        if not locations:
            raise ModuleError(f"addon {name!r} is declared but its package cannot be found")
        folder = Path(locations[0])
        found[name] = Addon(name, folder, load_manifest(folder), "entry point")
    return dict(sorted(found.items()))


def resolve_order(addons: Mapping[str, Addon | Manifest], names: Iterable[str]) -> list[str]:
    """``names`` and all their dependencies, dependencies first.

    The order is deterministic for a set of modules: by dependency depth, then by name.
    """
    manifests = {
        name: value.manifest if isinstance(value, Addon) else value
        for name, value in addons.items()
    }
    wanted: dict[str, None] = {}
    stack: list[tuple[str, str | None]] = [(name, None) for name in names]
    while stack:
        name, needed_by = stack.pop()
        if name in wanted:
            continue
        if name not in manifests:
            if needed_by:
                raise ModuleError(
                    f"module {needed_by!r} depends on {name!r}, which is not available"
                )
            raise ModuleError(f"module {name!r} is not available (check the addons path)")
        wanted[name] = None
        stack.extend((dep, name) for dep in manifests[name].depends)
    depth: dict[str, int] = {}
    visiting: list[str] = []

    def level(name: str) -> int:
        if name in depth:
            return depth[name]
        if name in visiting:
            cycle = [*visiting[visiting.index(name) :], name]
            raise ModuleError(f"circular dependency: {' -> '.join(cycle)}")
        visiting.append(name)
        deps = manifests[name].depends
        result = 1 + max((level(dep) for dep in deps), default=-1)
        visiting.pop()
        depth[name] = result
        return result

    return sorted(wanted, key=lambda name: (level(name), name))


def import_addon(name: str) -> ModuleType:
    """Import ``modora.addons.<name>`` (its ``__init__`` imports the models)."""
    try:
        return importlib.import_module(_PREFIX + name)
    except ModuleNotFoundError as exc:
        if exc.name in (_PREFIX + name, "modora.addons"):
            raise ModuleError(
                f"addon {name!r} cannot be imported (check the addons path)"
            ) from None
        raise


def model_definitions(name: str) -> list[type[BaseModel]]:
    """The model definitions of addon ``name``, in the order they were defined.

    Every model class bound at module level in the addon's package (or a submodule) and
    defined there counts.
    """
    import_addon(name)
    package = _PREFIX + name
    found: dict[type[BaseModel], None] = {}
    for module_name, module in list(sys.modules.items()):
        if module is None or not (module_name == package or module_name.startswith(package + ".")):
            continue
        for value in vars(module).values():
            if (
                isinstance(value, type)
                and issubclass(value, BaseModel)
                and value not in _BASE_CLASSES
                and value.__module__ == module_name
                and "_definitions" not in value.__dict__  # not a class composed by a registry
            ):
                found[value] = None
    return sorted(found, key=lambda cls: cls._definition_index)


def controller_definitions(name: str) -> list[type]:
    """The HTTP controller classes of addon ``name`` (classes deriving from
    :class:`modora.http.Controller` bound at module level in its package and defined there),
    in definition order."""
    from modora.http.routing import Controller

    import_addon(name)
    package = _PREFIX + name
    found: dict[type, None] = {}
    for module_name, module in list(sys.modules.items()):
        if module is None or not (module_name == package or module_name.startswith(package + ".")):
            continue
        for value in vars(module).values():
            if (
                isinstance(value, type)
                and issubclass(value, Controller)
                and value is not Controller
                and value.__module__ == module_name
            ):
                found[value] = None
    return sorted(found, key=lambda cls: cls._definition_index)


def forget_addons(names: Sequence[str]) -> None:
    """Remove imported addon modules from ``sys.modules`` (tests that rewrite addons)."""
    for module_name in list(sys.modules):
        for name in names:
            package = _PREFIX + name
            if module_name == package or module_name.startswith(package + "."):
                del sys.modules[module_name]
    importlib.invalidate_caches()
