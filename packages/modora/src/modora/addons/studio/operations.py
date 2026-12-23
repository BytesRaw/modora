# SPDX-License-Identifier: Apache-2.0
"""The changes of a customization as data, and the view extension they make (ARCHITECTURE §6.6).

A customization is a list of operations on the named nodes of a view, applied in order::

    {"op": "add", "node": NODE, "target": ITEM, "position": "before" | "after" | "inside"}
    {"op": "move", "item": ITEM, "target": ITEM, "position": …}
    {"op": "change", "item": ITEM, "set": {"string": "Ref", "invisible": CONDITION, …}}
    {"op": "remove", "item": ITEM}

An ``ITEM`` is ``{"tag": "field", "name": "email"}`` (no name for what a view has once, like
``sheet``), a ``NODE`` is ``{"tag", "attrs", "children"}``. A ``CONDITION`` is true, false or
``{"when": domain}``; :func:`expression` turns the domain into the expression of views.

:func:`merge` adds operations to a list and keeps it short: changes of one item are one
operation, bringing back what was removed drops the removal, removing what the customization
added drops the addition. ``restore`` is an operation only there: it takes back the changes of
an item. :func:`extension` turns the list into the ``ui.inherit`` tree of a ``sys.view``.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Callable, Collection, Iterable, Mapping
from typing import Any

from modora.exceptions import ValidationError
from modora.ui import Node

__all__ = ["describe", "expression", "extension", "literal", "merge"]

Operation = dict[str, Any]
Item = dict[str, Any]

POSITIONS = ("before", "after", "inside")
CONDITIONS = frozenset({"invisible", "readonly", "required", "column_invisible"})

ADDABLE: dict[str, frozenset[str]] = {
    "form": frozenset({"field", "group", "notebook", "page", "separator"}),
    "list": frozenset({"field"}),
    "kanban": frozenset({"field"}),
    "search": frozenset({"field", "filter", "group_by", "separator"}),
}
"""What the studio adds to each type of view (the types it changes)."""

_FIELD = {"name", "string", "help", "widget", "placeholder", "nolabel", "sum", "avg",
          "optional", *CONDITIONS}  # fmt: skip
ATTRIBUTES: dict[str, frozenset[str]] = {
    "field": frozenset(_FIELD),
    "group": frozenset({"name", "string", "invisible"}),
    "notebook": frozenset({"name", "invisible"}),
    "page": frozenset({"name", "string", "invisible"}),
    "separator": frozenset({"name", "string", "invisible"}),
    "button": frozenset({"name", "string", "invisible"}),
    "filter": frozenset({"name", "string", "domain", "rules", "invisible"}),
    "group_by": frozenset({"name", "field", "string", "invisible"}),
    "list": frozenset({"default_order"}),
    "kanban": frozenset({"default_order", "default_group_by"}),
}
"""What the studio sets on each kind of node."""

_NAME = re.compile(r"[A-Za-z_][\w.-]*\Z")


def _wrong(message: str) -> ValidationError:
    return ValidationError(message)


# ---------------------------------------------------------------- checking
def _item(value: Any) -> Item:
    if not isinstance(value, Mapping) or not isinstance(value.get("tag"), str):
        raise _wrong("A change names the node it is about.")
    tag, name = value["tag"], value.get("name")
    if not _NAME.match(tag) or (name is not None and not _NAME.match(str(name))):
        raise _wrong("A change names the node it is about.")
    return {"tag": tag} if name is None else {"tag": tag, "name": str(name)}


def _attributes(tag: str, attrs: Any, *, clearing: bool = False) -> dict[str, Any]:
    allowed = ATTRIBUTES.get(tag, frozenset())
    if not isinstance(attrs, Mapping):
        raise _wrong("The settings of a node are an object.")
    found: dict[str, Any] = {}
    for key, value in attrs.items():
        if key not in allowed or (clearing and key in ("name", "field")):
            raise _wrong(f"The studio does not set {key} of a {tag}.")
        if value is None:
            if clearing:
                found[key] = None
            continue
        if key in CONDITIONS:
            if isinstance(value, Mapping):
                expression(value.get("when"))
            elif not isinstance(value, bool):
                raise _wrong(f"{key} is yes, no or a condition.")
        elif key == "domain":
            if not isinstance(value, list):
                raise _wrong("A filter needs a domain.")
        elif key == "rules":  # how the editor shows the domain
            if not isinstance(value, Mapping):
                raise _wrong("The rules of a filter are an object.")
        elif key == "nolabel":
            value = bool(value)
        elif not isinstance(value, str):
            raise _wrong(f"{key} is a text.")
        found[key] = copy.deepcopy(value)
    return found


def _node(value: Any, view_type: str) -> dict[str, Any]:
    if not isinstance(value, Mapping) or value.get("tag") not in ADDABLE.get(view_type, ()):
        raise _wrong(f"The studio cannot add this to a {view_type}.")
    tag = value["tag"]
    children = value.get("children") or []
    if children and tag not in ("group", "notebook", "page"):
        raise _wrong(f"A {tag} holds nothing.")
    return {
        "tag": tag,
        "attrs": _attributes(tag, value.get("attrs") or {}),
        "children": [_node(child, view_type) for child in children],
    }


def _checked(operation: Any, view_type: str) -> Operation:
    if not isinstance(operation, Mapping):
        raise _wrong("A change is an object.")
    kind = operation.get("op")
    if kind in ("add", "move"):
        position = operation.get("position")
        if position not in POSITIONS:
            raise _wrong("A change goes before, after or inside a node.")
        found: Operation = {"op": kind, "target": _item(operation.get("target")),
                            "position": position}  # fmt: skip
        if kind == "add":
            found["node"] = _node(operation.get("node"), view_type)
        else:
            found["item"] = _item(operation.get("item"))
            if found["item"] == found["target"]:
                raise _wrong("A node cannot be moved beside itself.")
        return found
    if kind == "change":
        item = _item(operation.get("item"))
        return {"op": "change", "item": item,
                "set": _attributes(item["tag"], operation.get("set"), clearing=True)}  # fmt: skip
    if kind in ("remove", "restore"):
        return {"op": kind, "item": _item(operation.get("item"))}
    raise _wrong(f"Unknown change {kind!r}.")


# ---------------------------------------------------------------- merging
def _made(node: Mapping[str, Any]) -> Item:
    """The item an added node is."""
    name = node["attrs"].get("name")
    return {"tag": node["tag"]} if name is None else {"tag": node["tag"], "name": name}


def _names(operations: Iterable[Operation]) -> set[str]:
    found: set[str] = set()

    def walk(node: Mapping[str, Any]) -> None:
        found.add(str(node["attrs"].get("name")))
        for child in node["children"]:
            walk(child)

    for operation in operations:
        if operation["op"] == "add":
            walk(operation["node"])
    return found


def _name_nodes(node: dict[str, Any], taken: set[str]) -> None:
    """Give every added group, tab … a name of its own, so later changes can name it."""
    if "name" not in node["attrs"]:
        number = 1
        while (name := f"studio_{node['tag']}_{number}") in taken:
            number += 1
        node["attrs"]["name"] = name
        taken.add(name)
    for child in node["children"]:
        _name_nodes(child, taken)


def _find(operations: list[Operation], kind: str, item: Item) -> int | None:
    for index in range(len(operations) - 1, -1, -1):
        operation = operations[index]
        if (
            operation["op"] == kind
            and (_made(operation["node"]) if kind == "add" else operation["item"]) == item
        ):
            return index
    return None


def _leaned_on(operations: list[Operation], item: Item, start: int) -> bool:
    """Whether an operation from ``start`` on puts something beside or into ``item``."""
    return any(operation.get("target") == item for operation in operations[start:])


def merge(
    operations: Iterable[Operation],
    new: Iterable[Any],
    view_type: str,
    shown: Collection[str] = (),
) -> list[Operation]:
    """``operations`` followed by the ``new`` ones (checked), as short as it can be. ``shown``:
    the fields the modules' own view has; adding one of them moves it."""
    if view_type not in ADDABLE:
        raise _wrong(f"The studio does not change {view_type} views.")
    found = copy.deepcopy(list(operations))
    for raw in new:
        operation = _checked(raw, view_type)
        if operation["op"] == "add":
            _merge_add(found, operation, shown)
        else:
            _MERGE[operation["op"]](found, operation)
    return found


def _merge_add(found: list[Operation], operation: Operation, shown: Collection[str]) -> None:
    item = _made(operation["node"])
    removed = _find(found, "remove", item) if "name" in item else None
    if removed is not None or (item["tag"] == "field" and item.get("name") in shown):
        # what the view has (or had) goes to the place chosen now
        if removed is not None:
            del found[removed]
        _merge_move(found, {"op": "move", "item": item, "target": operation["target"],
                            "position": operation["position"]})  # fmt: skip
        if operation["node"]["attrs"].keys() - {"name"}:
            attrs = {k: v for k, v in operation["node"]["attrs"].items() if k != "name"}
            _merge_change(found, {"op": "change", "item": item, "set": attrs})
        return
    _name_nodes(operation["node"], _names(found))
    found.append(operation)


def _merge_move(found: list[Operation], operation: Operation) -> None:
    item = operation["item"]
    added = _find(found, "add", item)
    if added is not None and not _leaned_on(found, item, added + 1):
        made = found.pop(added)
        found.append({**made, "target": operation["target"], "position": operation["position"]})
        return
    earlier = _find(found, "move", item)
    if earlier is not None and not _leaned_on(found, item, earlier + 1):
        del found[earlier]
    found.append(operation)


def _merge_change(found: list[Operation], operation: Operation) -> None:
    item, values = operation["item"], operation["set"]
    added = _find(found, "add", item)
    if added is not None:
        attrs = found[added]["node"]["attrs"]
    else:
        index = _find(found, "change", item)
        if index is None:
            found.append({"op": "change", "item": item, "set": {}})
            index = len(found) - 1
        attrs = found[index]["set"]
    for key, value in values.items():
        if value is None:
            attrs.pop(key, None)
        else:
            attrs[key] = value
    found[:] = [o for o in found if o["op"] != "change" or o["set"]]


def _merge_remove(found: list[Operation], operation: Operation) -> None:
    item = operation["item"]
    added = _find(found, "add", item)
    if added is not None and not _leaned_on(found, item, added + 1):
        found[:] = [
            o for i, o in enumerate(found)
            if i != added and not (o["op"] in ("move", "change") and o["item"] == item)
        ]  # fmt: skip
        return
    if _find(found, "remove", item) is None:
        found.append(operation)


def _merge_restore(found: list[Operation], operation: Operation) -> None:
    item = operation["item"]
    removed = _find(found, "remove", item)
    if removed is not None:
        del found[removed]
        return
    found[:] = [o for o in found if o["op"] not in ("move", "change") or o["item"] != item]


_MERGE = {
    "move": _merge_move,
    "change": _merge_change,
    "remove": _merge_remove,
    "restore": _merge_restore,
}


# ---------------------------------------------------------------- the extension
def _selector(item: Mapping[str, Any]) -> str:
    """The selector of ``item``: the one ``ui.after(ui.field(name), …)`` makes."""
    name = f"[@name='{item['name']}']" if "name" in item else ""
    return f"//{item['tag']}{name}[not(ancestor::field)]"


def _stored(attrs: Mapping[str, Any]) -> dict[str, Any]:
    """Attributes as views store them: conditions as expressions, without the editor's own."""
    return {
        key: expression(value["when"]) if key in CONDITIONS and isinstance(value, Mapping)
        else value
        for key, value in attrs.items() if key != "rules"
    }  # fmt: skip


def _build(node: Mapping[str, Any]) -> Node:
    return Node(node["tag"], _stored(node["attrs"]), [_build(child) for child in node["children"]])


def extension(operations: Iterable[Operation]) -> Node:
    """The ``ui.inherit`` tree that makes ``operations`` on a view."""
    changes: list[Node] = []
    for operation in operations:
        kind = operation["op"]
        if kind in ("add", "move"):
            expr, position = _selector(operation["target"]), operation["position"]
            put = (
                _build(operation["node"]) if kind == "add"
                else Node("move", {"expr": _selector(operation["item"])})
            )  # fmt: skip
            changes.append(Node("xpath", {"expr": expr, "position": position}, [put]))
        elif kind == "change":
            changes.append(Node("xpath", {
                "expr": _selector(operation["item"]), "position": "attributes",
                "set": _stored(operation["set"]),
            }))  # fmt: skip
        else:
            expr = _selector(operation["item"])
            changes.append(Node("xpath", {"expr": expr, "position": "replace"}))
    return Node("inherit", {}, changes)


def describe(operation: Operation) -> str:
    """``operation`` in a few words, for messages: ``move field email``."""
    item = _made(operation["node"]) if operation["op"] == "add" else operation["item"]
    return " ".join(str(part) for part in (operation["op"], item["tag"], item.get("name")) if part)


# ---------------------------------------------------------------- conditions
_COMPARE = {"=": "==", "!=": "!=", "<": "<", "<=": "<=", ">": ">", ">=": ">=",
            "in": "in", "not in": "not in"}  # fmt: skip


def literal(value: Any) -> str:
    """``value`` as an expression of views writes it."""
    if value is None or isinstance(value, bool | int | float | str):
        return repr(value)
    if isinstance(value, list | tuple):
        return "[" + ", ".join(literal(one) for one in value) + "]"
    raise _wrong("A condition compares with texts, numbers, dates and choices.")


def _term(term: Any, write: Callable[[Any], str]) -> str:
    if not isinstance(term, list | tuple) or len(term) != 3:
        raise _wrong("A condition compares a field with a value.")
    name, operator, value = term
    if not isinstance(name, str) or not name.isidentifier() or operator not in _COMPARE:
        raise _wrong(f"A condition on a screen cannot use {name} {operator}.")
    if value is False or value is None:  # empty, whatever the type of the field
        return f"not {name}" if operator == "=" else f"not (not {name})"
    if operator in ("in", "not in") and not isinstance(value, list | tuple):
        raise _wrong("Choose the values to compare with.")
    return f"{name} {_COMPARE[operator]} {write(value)}"


def expression(domain: Any, write: Callable[[Any], str] = literal) -> str:
    """A domain on the record shown (``[["state", "=", "draft"]]``, with ``"|"``, ``"&"`` and
    ``"!"`` before their terms) as an expression of views (§6.5): ``state == 'draft'``.
    ``write`` turns a value into text."""
    if not isinstance(domain, list) or not domain:
        raise _wrong("A condition needs at least one rule.")
    stack: list[str] = []
    try:
        for token in reversed(domain):
            if token == "!":
                stack.append(f"not ({stack.pop()})")
            elif token in ("|", "&"):
                first, second = stack.pop(), stack.pop()
                stack.append(f"({first} {'or' if token == '|' else 'and'} {second})")
            else:
                stack.append(_term(token, write))
    except IndexError:
        raise _wrong("The condition is not complete.") from None
    return " and ".join(reversed(stack))
