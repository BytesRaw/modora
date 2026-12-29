# SPDX-License-Identifier: Apache-2.0
"""What a database's models look like, as JSON (``modora introspect``).

For developers and coding agents writing addons: the models of the installed modules, their
fields (type, label, help, relation, options, flags, the module that brought each), their
methods (signature, first docstring line, whether clients may call them, the markers
``@api.model``, ``@api.readonly``, ``@api.automatable``, ``@api.tool``) and their views
(external id, type, the view they extend, and optionally the combined architecture).
Read from a loaded registry: no code is run beyond describing it.
"""

from __future__ import annotations

import inspect
from collections.abc import Iterable
from typing import Any

from modora import __version__
from modora.orm import api
from modora.orm.models import BaseModel
from modora.orm.registry import module_of

#: Field attributes reported when set (others are always reported).
_FIELD_FLAGS = ("required", "readonly", "index", "translate", "private", "company_dependent")
_BASE_METHODS = frozenset(name for name in dir(BaseModel) if not name.startswith("__"))


def introspect(env: Any, models: Iterable[str] | None = None, *, addon: str | None = None,
               private: bool = False, arch: bool = False) -> dict[str, Any]:  # fmt: skip
    """The description of ``models`` (default: every model; with ``addon``: those the addon
    defines or extends). ``private`` adds the methods starting with ``_``; ``arch`` adds each
    model's combined view architectures."""
    registry = env.registry
    names = sorted(models) if models else sorted(registry.models)
    unknown = [name for name in names if name not in registry.models]
    if unknown:
        raise ValueError(f"unknown models: {', '.join(unknown)}")
    described = {}
    for name in names:
        cls = registry.models[name]
        modules = _modules(cls)
        if addon and addon not in modules:
            continue
        described[name] = _model(env, cls, modules, private=private, arch=arch)
    return {
        "modora": __version__,
        "modules": sorted(registry.modules),
        "models": described,
    }


def _modules(cls: Any) -> list[str]:
    """The modules that define or extend the model, in load order."""
    found: list[str] = []
    for definition in getattr(cls, "_definitions", ()):
        module = definition.__dict__.get("_module") or module_of(definition)
        if module and module not in found:
            found.append(module)
    return found


def _model(env: Any, cls: Any, modules: list[str], *, private: bool,
           arch: bool) -> dict[str, Any]:  # fmt: skip
    kind = "abstract" if cls._abstract else "transient" if cls._transient else "model"
    result: dict[str, Any] = {
        "description": cls._description,
        "kind": kind,
        "modules": modules,
        "table": None if cls._abstract or cls._virtual else cls._table,
        "order": cls._order,
        "rec_name": cls._rec_name,
        "fields": {name: _field(env, cls, field) for name, field in sorted(cls._fields.items())},
        "methods": _methods(cls, private),
    }
    if not cls._abstract:
        result["views"] = _views(env, cls._name, arch)
    return result


def _field(env: Any, cls: Any, field: Any) -> dict[str, Any]:
    info: dict[str, Any] = {"type": field.type, "string": field.string}
    if field.help:
        info["help"] = field.help
    if getattr(field, "comodel_name", None):
        info["relation"] = field.comodel_name
    if getattr(field, "inverse_name", None):
        info["inverse_name"] = field.inverse_name
    if field.type == "selection":
        try:
            info["selection"] = [list(item) for item in field.get_values(env[cls._name])]
        except Exception:  # a selection computed from data that is not there
            info["selection"] = None
    for flag in _FIELD_FLAGS:
        if getattr(field, flag, False):
            info[flag] = True
    if field.formula is not None:
        info["formula"] = field.formula.source
        info["store"] = field.saved
    elif field.compute and not field.custom:
        info["compute"] = field.compute if isinstance(field.compute, str) else True
        info["store"] = bool(field.store)
    if field.related:
        info["related"] = ".".join(field.related) if isinstance(field.related, list | tuple) else (
            field.related)  # fmt: skip
    if field.groups:
        info["groups"] = field.groups
    if not getattr(field, "ai", True):
        info["ai"] = False
    if getattr(field, "custom", False):
        info["custom"] = True
    if field.module:
        info["module"] = field.module
    return info


def _methods(cls: Any, private: bool) -> list[dict[str, Any]]:
    methods = []
    for name in sorted(dir(cls)):
        if name.startswith("__") or (name.startswith("_") and not private):
            continue
        if name in _BASE_METHODS and name not in cls.__dict__:
            continue  # the ORM's own methods, the same on every model
        function = inspect.getattr_static(cls, name, None)
        function = getattr(function, "__func__", function)
        if not inspect.isfunction(function):
            continue
        try:
            signature = str(inspect.signature(function)).replace("(self, ", "(").replace(
                "(self)", "()")  # fmt: skip
        except (TypeError, ValueError):
            signature = "(...)"
        info: dict[str, Any] = {
            "name": name,
            "signature": signature,
            "public": api.is_public_method(cls, name),
            "module": _owner(cls, name),
        }
        doc = inspect.getdoc(function)
        if doc:
            info["doc"] = doc.split("\n\n", 1)[0].replace("\n", " ")
        for marker, key in (("_api_model", "model"), ("_api_readonly", "readonly")):
            if getattr(function, marker, False):
                info[key] = True
        if api.is_automatable(cls, name):
            info["automatable"] = True
        if info["public"] and api.tool_options(cls, name) is not None:
            info["tool"] = api.tool_options(cls, name)
        methods.append(info)
    return methods


def _owner(cls: Any, name: str) -> str | None:
    """The module whose definition brought the method first (``None``: the ORM)."""
    for definition in getattr(cls, "_definitions", ()):
        if name in definition.__dict__:
            return definition.__dict__.get("_module") or module_of(definition)
    return None


def _views(env: Any, model: str, arch: bool) -> list[dict[str, Any]]:
    if "sys.view" not in env.registry:
        return []
    rows = env["sys.view"].with_context(active_test=False).search(
        [("model", "=", model)], order="type, priority, id")  # fmt: skip
    views = []
    for row in rows:
        view: dict[str, Any] = {"id": row.name, "type": row.type, "priority": row.priority}
        if row.inherit_id:
            view["inherit_id"] = row.inherit_id.name
        if not row.active:
            view["active"] = False
        views.append(view)
    if arch:
        types = sorted({row.type for row in rows if not row.inherit_id})
        if types:
            combined = env[model].get_views([[None, t] for t in types])
            for view in views:
                if not view.get("inherit_id"):
                    view["arch"] = combined.get("views", {}).get(view["type"], {}).get("arch")
    return views
