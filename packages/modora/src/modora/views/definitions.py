# SPDX-License-Identifier: Apache-2.0
"""The ``@view`` decorator and the view definitions a registry collects (ARCHITECTURE §6.2).

::

    class ShopOrder(models.Model):
        _inherit = "shop.order"

        @view(id="order_list", type="list")          # external id: shop.order_list
        def _view_list(self):
            return ui.list(ui.field("name"), ui.field("amount_total", sum="Total"))

A view method runs when its module is installed or upgraded, not per request, on an empty
recordset of the model, and returns a :class:`~modora.ui.Node` tree. View methods are never
callable over RPC.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, TypeVar

from modora.orm.client import VIEW_TYPES
from modora.ui import Node
from modora.views.validation import ViewError, validate

if TYPE_CHECKING:
    from modora.orm.environment import Environment
    from modora.orm.models import BaseModel
    from modora.orm.registry import Registry

__all__ = ["VIEW_MODES", "ViewDefinition", "collect_views", "view", "view_records"]

F = TypeVar("F", bound=Callable[..., Any])

VIEW_MODES = ("primary", "extension")
DEFAULT_PRIORITY = 16
_ID = re.compile(r"[a-z_][a-z0-9_]*\Z")
_REF = re.compile(r"([a-z_][a-z0-9_]*\.)?[a-z_][a-z0-9_]*\Z")


@dataclass(frozen=True, slots=True)
class _ViewSpec:
    id: str
    type: str | None
    inherit_id: str | None
    mode: str
    priority: int


def view(
    *,
    id: str,
    type: str | None = None,
    inherit_id: str | None = None,
    mode: str | None = None,
    priority: int = DEFAULT_PRIORITY,
) -> Callable[[F], F]:
    """Declare a view method.

    :param id: the view's name in its module; the external id is ``<module>.<id>``.
    :param type: one of ``VIEW_TYPES`` (``list``, ``form``, ``kanban``, ``pivot`` …; required
        unless ``inherit_id`` is given: an inheriting view has the type of the view it
        inherits).
    :param inherit_id: external id (``module.name``, or ``name`` in the same module) of the
        view this one modifies (ARCHITECTURE §6.3).
    :param mode: ``extension`` (the default with ``inherit_id``): the changes apply to the
        inherited view; ``primary`` (the default without): a view of its own, which with
        ``inherit_id`` starts from the inherited view's architecture.
    :param priority: among the primary views of a type, the client opens the lowest first.
    """
    if not isinstance(id, str) or not _ID.match(id):
        raise ValueError(f"@view id {id!r}: use lowercase letters, digits and underscores")
    if type is not None and type not in VIEW_TYPES:
        raise ValueError(f"@view {id}: unknown type {type!r} (use {', '.join(VIEW_TYPES)})")
    if inherit_id is None and type is None:
        raise ValueError(f"@view {id}: give a type (or inherit_id)")
    if inherit_id is not None and not _REF.match(inherit_id):
        raise ValueError(f"@view {id}: inherit_id {inherit_id!r} is not an external id")
    mode = mode or ("extension" if inherit_id else "primary")
    if mode not in VIEW_MODES:
        raise ValueError(f"@view {id}: unknown mode {mode!r} (use {', '.join(VIEW_MODES)})")
    if mode == "extension" and inherit_id is None:
        raise ValueError(f"@view {id}: an extension view needs inherit_id")
    if not isinstance(priority, int) or isinstance(priority, bool):
        raise ValueError(f"@view {id}: priority must be an integer")
    spec = _ViewSpec(id, type, inherit_id, mode, priority)

    def decorate(method: F) -> F:
        method._view = spec  # type: ignore[attr-defined]
        method._api_private = True  # type: ignore[attr-defined]
        return method

    return decorate


@dataclass(frozen=True, slots=True)
class ViewDefinition:
    """A ``@view`` method found in a model definition of a registry."""

    xml_id: str
    """External id, ``<module>.<id>``."""
    model: str
    type: str
    """View type (an inheriting view has the type of the view it inherits)."""
    inherit_id: str | None
    """External id of the inherited view, with its module."""
    mode: str
    priority: int
    module: str
    method: Callable[..., Any]

    def build(self, env: Environment) -> Node:
        """Run the view method and check its result: a view without ``inherit_id`` is
        validated; an inheriting view must return ``ui.inherit(...)``, and is validated once
        combined with the view it inherits (:func:`modora.views.inheritance.combine`)."""
        from modora.views.inheritance import check_changes

        records = env[self.model]
        arch = self.method(records)
        if not isinstance(arch, Node):
            raise ViewError(f"{self.xml_id}: the view method returned {arch!r}, not a ui node")
        if self.inherit_id is None:
            validate(arch, type(records), self.type, view=self.xml_id)
        else:
            check_changes(arch, self.xml_id)
        return arch


def _definitions_of(
    model: type[BaseModel], module_of: Callable[[type], str | None]
) -> Iterator[tuple[ViewDefinition, str]]:
    for definition in model._definitions:
        module = definition.__dict__.get("_module") or module_of(definition)
        for attr, value in definition.__dict__.items():
            spec = getattr(value, "_view", None)
            if not isinstance(spec, _ViewSpec):
                continue
            where = f"{definition.__qualname__}.{attr}"
            if not module:
                raise ViewError(f"{where}: a view must be defined in an addon (or set _module)")
            if model._abstract:
                raise ViewError(f"{where}: {model._name} is abstract and cannot have views")
            inherit_id = spec.inherit_id
            if inherit_id is not None and "." not in inherit_id:
                inherit_id = f"{module}.{inherit_id}"
            yield (
                ViewDefinition(
                    xml_id=f"{module}.{spec.id}",
                    model=model._name,
                    type=spec.type or "",  # resolved from the inherited view by collect_views
                    inherit_id=inherit_id,
                    mode=spec.mode,
                    priority=spec.priority,
                    module=module,
                    method=value,
                ),
                where,
            )


def collect_views(registry: Registry) -> dict[str, ViewDefinition]:
    """The ``@view`` methods of the registry's models, by external id, in definition order."""
    from modora.orm.registry import module_of

    found: dict[str, ViewDefinition] = {}
    places: dict[str, str] = {}
    for model in registry.values():
        for definition, where in _definitions_of(model, module_of):
            if definition.xml_id in found:
                raise ViewError(
                    f"{where}: view {definition.xml_id} is already defined by "
                    f"{places[definition.xml_id]}"
                )
            found[definition.xml_id] = definition
            places[definition.xml_id] = where

    def resolve(xml_id: str, chain: tuple[str, ...]) -> ViewDefinition:
        definition = found[xml_id]
        if definition.inherit_id is None:
            return definition
        parent_id = definition.inherit_id
        assert parent_id is not None
        if parent_id not in found:
            raise ViewError(f"{places[xml_id]}: inherits unknown view {parent_id}")
        if parent_id in chain:
            raise ViewError(f"{places[xml_id]}: circular view inheritance through {parent_id}")
        parent = resolve(parent_id, (*chain, parent_id))
        if parent.model != definition.model:
            raise ViewError(
                f"{places[xml_id]}: inherits {parent_id}, a view of {parent.model}, "
                f"not {definition.model}"
            )
        if definition.type not in ("", parent.type):
            raise ViewError(f"{places[xml_id]}: inherits {parent_id}, a {parent.type} view")
        found[xml_id] = definition = replace(definition, type=parent.type)
        return definition

    for xml_id in list(found):
        resolve(xml_id, (xml_id,))
    return found


def view_records(env: Environment, module: str) -> list[Any]:
    """Data operations storing the views of ``module`` as ``sys.view`` records (parents
    first), for the module loader."""
    from modora.data import record, ref

    registry = env.registry
    own = [d for d in registry.views.values() if d.module == module]
    depth: dict[str, int] = {}

    def level(definition: ViewDefinition) -> int:
        if definition.xml_id not in depth:
            parent = registry.views.get(definition.inherit_id or "")
            depth[definition.xml_id] = 0 if parent is None else level(parent) + 1
        return depth[definition.xml_id]

    return [
        record(
            definition.xml_id,
            "sys.view",
            name=definition.xml_id,
            model=definition.model,
            type=definition.type,
            arch=definition.build(env).to_json(),
            inherit_id=ref(definition.inherit_id) if definition.inherit_id else False,
            mode=definition.mode,
            priority=definition.priority,
            active=True,
        )
        for definition in sorted(own, key=level)  # stable: definition order within a level
    ]
