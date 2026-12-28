# SPDX-License-Identifier: Apache-2.0
"""Where a view shows: the screens that open it and the lines of forms (ARCHITECTURE §6.6).

A view of a model that several forms show their lines with is changed for all of them, so the
studio says which they are before it changes one.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from modora.orm import Environment
from modora.orm.client import shows_lines
from modora.ui import Node
from modora.views.inheritance import combine

__all__ = ["line_types", "lines_shown", "screens"]


def line_types(type_: str, node: Node) -> tuple[str, ...]:
    """The types of the views that a field node shows its lines with; none when it shows tags."""
    given = {child.tag for child in node.children}
    if not shows_lines(type_, node.attrs, bool(given or node.attrs.get("views"))):
        return ()
    shown = [part.strip() for part in str(node.attrs.get("mode") or "list").split(",")]
    return tuple(dict.fromkeys([*shown, "form"]))


def _default(env: Environment, model: str, view_type: str) -> int | None:
    return env["studio.customization"]._primary(model, view_type).id or None


def lines_shown(env: Environment, model: str, view_type: str) -> dict[int | None, list[str]]:
    """The fields of forms whose lines are records of ``model`` shown with a stored view of
    ``view_type`` (not one of their own): their titles, by the id of the view; ``None`` for the
    one made from the model's fields."""
    env = env(su=True)
    views, models = env["sys.view"], env.registry.models
    found: dict[int | None, list[str]] = {}
    default = _default(env, model, view_type)
    named = views._by_external_id()

    def fields(node: Node, holder: Any) -> Iterator[tuple[Any, Any, Node]]:
        field = holder._fields.get(node.attrs.get("name")) if node.tag == "field" else None
        target = models.get(getattr(field, "comodel_name", None) or "")
        if field is not None and target is not None:
            yield holder, field, node
        for child in node.children:
            yield from fields(child, target if node.tag == "field" else holder)

    holders = [
        name for name, cls in models.items()
        if any(field.type in ("one2many", "many2many") for field in cls._fields.values())
    ]  # fmt: skip
    forms = [
        (cls, combine(rows, row.id, cls))
        for name, rows in views._rows_by_model(holders).items() for cls in (models[name],)
        for row in rows.values() if (row.type, row.mode) == ("form", "primary")
    ]  # fmt: skip
    for cls, arch in forms:
        for holder, field, node in fields(arch, cls):
            if field.comodel_name != model or any(c.tag == view_type for c in node.children):
                continue
            if view_type not in line_types(field.type, node):
                continue
            label = env[holder._name].fields_get([field.name], ["string"])[field.name]["string"]
            title = f"{holder._description or holder._name}: {node.attrs.get('string') or label}"
            name = (node.attrs.get("views") or {}).get(view_type)
            titles = found.setdefault(named.get(name) if name else default, [])
            if title not in titles:
                titles.append(title)
    return found


def screens(env: Environment, model: str, view_type: str) -> list[str]:
    """The names of the actions that open records of ``model`` with their view of the type."""
    actions = env["sys.action"].sudo().search(
        [("type", "=", "window"), ("res_model", "=", model), ("customization_id", "=", False)]
    )  # fmt: skip
    return list(dict.fromkeys(
        action.name for action in actions
        if view_type in [part.strip() for part in (action.view_mode or "").split(",")]
    ))  # fmt: skip
