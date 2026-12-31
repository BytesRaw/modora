# SPDX-License-Identifier: Apache-2.0
"""Addon manifests: ``__manifest__.py`` files holding one dict literal.

A manifest is read with :func:`ast.literal_eval`, never executed. :func:`load_manifest`
validates every key and reports problems as :class:`ManifestError` with the file path::

    {
        "name": "Shop",
        "version": "0.1.0",
        "summary": "Orders and order lines",
        "depends": ["contact"],
        "data": ["security/groups.py", "security/sys.access.csv"],
        "demo": ["demo/orders.py"],
        "license": "Apache-2.0",
        "application": True,
        "modora": ">=0.2",
    }
"""

from __future__ import annotations

import ast
import operator
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from modora import __version__

__all__ = [
    "MANIFEST_FILE",
    "Manifest",
    "ManifestError",
    "load_manifest",
    "parse_version",
    "version_matches",
]

MANIFEST_FILE = "__manifest__.py"
_MODULE_NAME = re.compile(r"^[a-z][a-z0-9_]*$")
_VERSION = re.compile(r"^\d+(\.\d+){1,3}$")
_HOOK_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_CONDITION = re.compile(r"^(?P<op>>=|<=|==|!=|>|<)\s*(?P<version>\d+(\.\d+){0,3})$")
_COMPARE: dict[str, Callable[[Any, Any], bool]] = {
    ">=": operator.ge, "<=": operator.le, "==": operator.eq, "!=": operator.ne,
    ">": operator.gt, "<": operator.lt,
}  # fmt: skip
_DATA_SUFFIXES = (".py", ".csv")


class ManifestError(ValueError):
    """A manifest is missing, unreadable or invalid."""


def parse_version(version: str) -> tuple[int, ...]:
    """``"0.10.2"`` → ``(0, 10, 2)``, for ordering versions numerically."""
    if not _VERSION.match(version):
        raise ValueError(f"invalid version {version!r} (expected numbers like '1.2.0')")
    return tuple(int(part) for part in version.split("."))


def version_matches(version: str, wanted: str) -> bool:
    """Whether ``version`` satisfies every condition of ``wanted`` (``">=0.2,<0.4"``; missing
    numbers are 0). A pre-release counts as its release: ``0.2.0rc1`` satisfies ``>=0.2``."""
    release = re.match(r"\d+(\.\d+)*", version)
    current = _numbers(release.group()) if release else (0,)
    for condition in filter(None, (part.strip() for part in wanted.split(","))):
        match = _CONDITION.match(condition)
        if match is None:
            raise ValueError(f"invalid version condition {condition!r} (expected e.g. '>=0.2')")
        if not _COMPARE[match["op"]](current, _numbers(match["version"])):
            return False
    return True


def _numbers(version: str) -> tuple[int, ...]:
    numbers = [int(part) for part in version.split(".")]
    while numbers and not numbers[-1]:  # 0.2 and 0.2.0 are one version
        numbers.pop()
    return tuple(numbers)


@dataclass(frozen=True, slots=True)
class Manifest:
    """The validated content of an addon's ``__manifest__.py``."""

    name: str  # the technical name: the addon's folder / package name
    path: Path  # the addon folder
    title: str
    version: str = "0.1.0"
    summary: str = ""
    description: str = ""
    author: str = ""
    website: str = ""
    category: str = ""
    license: str = "Apache-2.0"
    depends: tuple[str, ...] = ()
    data: tuple[str, ...] = ()
    demo: tuple[str, ...] = ()
    application: bool = False
    auto_install: bool | tuple[str, ...] = False
    installable: bool = True
    pre_init: str | None = None
    post_init: str | None = None
    uninstall: str | None = None
    switched_on: str | None = None
    connects: str = ""
    """Of a connection: what joining the apps it depends on changes (ARCHITECTURE §5.11)."""
    modora: str = ""
    """The Modora versions the module works with, e.g. ``">=0.2,<0.4"`` (empty: any)."""
    raw: Mapping[str, Any] = field(default_factory=dict, compare=False, repr=False)

    @property
    def version_info(self) -> tuple[int, ...]:
        return parse_version(self.version)

    @property
    def incompatible(self) -> str | None:
        """Why this version of Modora cannot run the module, or ``None``."""
        if version_matches(__version__, self.modora):
            return None
        return (f"module {self.name!r} {self.version} needs Modora {self.modora}, "
                f"this is {__version__}")  # fmt: skip

    def files(self, kind: str) -> list[Path]:
        """Absolute paths of the ``data`` or ``demo`` files, in manifest order."""
        return [self.path / name for name in getattr(self, kind)]


# key → (type description, validator returning the normalised value)
def _string(key: str, value: Any) -> str:
    if not isinstance(value, str):
        raise ManifestError(f"key {key!r} must be a string, got {value!r}")
    return value


def _bool(key: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise ManifestError(f"key {key!r} must be True or False, got {value!r}")
    return value


def _names(key: str, value: Any) -> tuple[str, ...]:
    if not isinstance(value, list | tuple) or not all(isinstance(v, str) for v in value):
        raise ManifestError(f"key {key!r} must be a list of module names, got {value!r}")
    for name in value:
        if not _MODULE_NAME.match(name):
            raise ManifestError(f"key {key!r}: invalid module name {name!r}")
    if len(set(value)) != len(value):
        raise ManifestError(f"key {key!r} lists a module twice")
    return tuple(value)


def _files(key: str, value: Any) -> tuple[str, ...]:
    if not isinstance(value, list | tuple) or not all(isinstance(v, str) for v in value):
        raise ManifestError(f"key {key!r} must be a list of file paths, got {value!r}")
    for name in value:
        path = Path(name)
        if path.is_absolute() or ".." in path.parts:
            raise ManifestError(f"key {key!r}: {name!r} must be a path inside the addon")
        if path.suffix not in _DATA_SUFFIXES:
            raise ManifestError(f"key {key!r}: {name!r} must be a .py or .csv file")
    return tuple(value)


def _version(key: str, value: Any) -> str:
    value = _string(key, value)
    try:
        parse_version(value)
    except ValueError as exc:
        raise ManifestError(f"key {key!r}: {exc}") from None
    return value


def _requirement(key: str, value: Any) -> str:
    value = _string(key, value)
    try:
        version_matches(__version__, value)
    except ValueError as exc:
        raise ManifestError(f"key {key!r}: {exc}") from None
    return value


def _auto_install(key: str, value: Any) -> bool | tuple[str, ...]:
    if isinstance(value, bool):
        return value
    return _names(key, value)


def _hook(key: str, value: Any) -> str:
    value = _string(key, value)
    if not _HOOK_NAME.match(value):
        raise ManifestError(f"key {key!r} must name a function of the addon package")
    return value


_KEYS = {
    "name": _string,
    "version": _version,
    "summary": _string,
    "description": _string,
    "author": _string,
    "website": _string,
    "category": _string,
    "license": _string,
    "depends": _names,
    "data": _files,
    "demo": _files,
    "application": _bool,
    "auto_install": _auto_install,
    "installable": _bool,
    "pre_init": _hook,
    "post_init": _hook,
    "uninstall": _hook,
    "switched_on": _hook,
    "connects": _string,
    "modora": _requirement,
}


def _fits(raw: Mapping[Any, Any]) -> bool:
    """Whether the manifest ``raw`` is for this version of Modora."""
    return "modora" not in raw or version_matches(
        __version__, _requirement("modora", raw["modora"])
    )


def load_manifest(addon_path: Path | str) -> Manifest:
    """Read and validate the manifest of the addon folder ``addon_path``."""
    folder = Path(addon_path)
    name = folder.name
    file = folder / MANIFEST_FILE
    try:
        source = file.read_text(encoding="utf-8")
    except OSError as exc:
        raise ManifestError(f"{file}: cannot read the manifest ({exc.strerror})") from None
    try:
        raw = ast.literal_eval(source.strip() or "None")
    except (SyntaxError, ValueError) as exc:
        detail = exc.msg if isinstance(exc, SyntaxError) else "only literals are allowed"
        raise ManifestError(f"{file}: not a dict literal ({detail})") from None
    if not isinstance(raw, dict):
        raise ManifestError(f"{file}: the manifest must be a dict literal")
    try:
        if not _MODULE_NAME.match(name):
            raise ManifestError(
                f"invalid module name {name!r} (lowercase letters, digits and _, "
                "starting with a letter)"
            )
        unknown = sorted(set(raw) - set(_KEYS))
        if unknown and not _fits(raw):
            # written for another version, which may know more keys: found, but not installable
            raw = {key: value for key, value in raw.items() if key in _KEYS}
        elif unknown:
            raise ManifestError(
                f"unknown key(s) {', '.join(map(repr, unknown))}; allowed: {', '.join(_KEYS)}"
            )
        if "name" not in raw:
            raise ManifestError("missing required key 'name'")
        values = {key: _KEYS[key](key, value) for key, value in raw.items()}
        if name in values.get("depends", ()):
            raise ManifestError("a module cannot depend on itself")
        if values.get("connects"):
            if values.get("auto_install") or values.get("application"):
                raise ManifestError("a module with 'connects' is switched on by hand: it is "
                                    "neither 'auto_install' nor an 'application'")  # fmt: skip
        elif "switched_on" in values:
            raise ManifestError("key 'switched_on' is for modules with 'connects'")
        for kind in ("data", "demo"):
            for entry in values.get(kind, ()):
                if not (folder / entry).is_file():
                    raise ManifestError(f"key {kind!r}: file {entry!r} not found")
    except ManifestError as exc:
        raise ManifestError(f"{file}: {exc}") from None
    title = values.pop("name")
    return Manifest(name=name, path=folder, title=title, raw=raw, **values)
