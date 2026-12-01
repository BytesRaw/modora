# SPDX-License-Identifier: Apache-2.0
"""``modora scaffold``: a new addon written from the templates in ``templates/addon``.

The addon folder is also a Python project (ARCHITECTURE §5.1, §5.3): ``pyproject.toml`` with
the ``modora.addons`` entry point, the manifest, one model file holding the model's fields,
computed field, constraint, actions and views, its access rule, a window action with menus,
tests and a README. It installs and its tests pass as generated, so it is a starting point to
edit rather than a sketch to complete.

Templates are :class:`string.Template` files (``$name`` placeholders); ``__model_file__`` in a
template's path is replaced by the model's file name.
"""

from __future__ import annotations

import keyword
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from string import Template

from modora import __version__

__all__ = ["TEMPLATES", "Names", "ScaffoldError", "names_for", "scaffold"]

TEMPLATES = Path(__file__).parent / "templates" / "addon"
_MODULE = re.compile(r"^[a-z][a-z0-9_]*$")
_MODEL = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")


class ScaffoldError(ValueError):
    """The addon cannot be created as asked (the message says why)."""


@dataclass(frozen=True)
class Names:
    """What the templates substitute."""

    module: str
    """Technical name of the addon (``library``)."""
    title: str
    """Display name (``Library``)."""
    summary: str
    model: str
    """The model's ``_name`` (``library.book``)."""
    model_class: str
    """Its class name (``LibraryBook``)."""
    model_file: str
    """Its file name in ``models/`` and the stem of its external ids (``book``)."""
    model_ref: str
    """The model name with underscores (``library_book``)."""
    model_label: str
    """``_description`` (``Book``)."""
    model_plural: str
    """Menu and action label (``Books``)."""
    path: str
    """The action's address in the web client (``library-books``)."""
    package: str
    """The Python distribution (``modora-library``)."""
    license: str
    modora_version: str
    """The lowest ``modora`` version the addon declares (this one's ``major.minor``)."""
    addons_parent: str
    """The folder holding the addon, as given (for the README's commands)."""


def names_for(
    module: str,
    *,
    model: str | None = None,
    title: str | None = None,
    license: str = "Apache-2.0",
    package: str | None = None,
    addons_parent: str = "addons",
) -> Names:
    """The template values for an addon ``module`` (checked; raises :class:`ScaffoldError`)."""
    if not _MODULE.match(module) or keyword.iskeyword(module):
        raise ScaffoldError(
            f"invalid module name {module!r}: use lowercase letters, digits and underscores, "
            "starting with a letter (it becomes the Python package modora.addons.<name>)"
        )
    model = model or f"{module}.item"
    if not _MODEL.match(model):
        raise ScaffoldError(
            f"invalid model name {model!r}: dotted lowercase words, e.g. {module}.book"
        )
    parts = model.split(".")
    model_file = parts[-1]
    if keyword.iskeyword(model_file):
        raise ScaffoldError(f"the last part of the model name cannot be {model_file!r}")
    label = model_file.replace("_", " ").capitalize()
    title = title or module.replace("_", " ").title()
    if not license.strip():
        raise ScaffoldError("the license cannot be empty (an SPDX identifier, e.g. Apache-2.0)")
    major, minor = __version__.split(".")[:2]
    return Names(
        module=module,
        title=title,
        summary=f"{label} records with a workflow, views and menus",
        model=model,
        model_class="".join(part.replace("_", " ").title().replace(" ", "") for part in parts),
        model_file=model_file,
        model_ref=model.replace(".", "_"),
        model_label=label,
        model_plural=_plural(label),
        path=f"{module}-{_plural(model_file)}".replace("_", "-"),
        package=package or f"modora-{module.replace('_', '-')}",
        license=license.strip(),
        modora_version=f"{major}.{minor}",
        addons_parent=addons_parent,
    )


def _plural(word: str) -> str:
    """English plural of a label (``book`` → ``books``, ``entry`` → ``entries``)."""
    if re.search(r"[^aeiou]y$", word):
        return word[:-1] + "ies"
    if re.search(r"(s|x|z|ch|sh)$", word):
        return word + "es"
    return word + "s"


def scaffold(dest: Path, names: Names) -> list[Path]:
    """Write the addon ``names.module`` into folder ``dest`` (created if needed); returns
    the files written. Raises :class:`ScaffoldError` when the addon folder exists already."""
    import importlib.metadata

    from modora.modules.discovery import ENTRY_POINT_GROUP

    target = dest / names.module
    if target.exists():
        raise ScaffoldError(f"{target} exists already")
    installed = {e.name for e in importlib.metadata.entry_points(group=ENTRY_POINT_GROUP)}
    if names.module in installed:
        raise ScaffoldError(
            f"an addon named {names.module!r} is installed already; choose another name"
        )
    values = asdict(names)
    written: list[Path] = []
    for template in sorted(TEMPLATES.rglob("*.tmpl")):
        relative = template.relative_to(TEMPLATES).as_posix().removesuffix(".tmpl")
        path = target / relative.replace("__model_file__", names.model_file)
        content = Template(template.read_text(encoding="utf-8")).substitute(values)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
        written.append(path)
    return written
