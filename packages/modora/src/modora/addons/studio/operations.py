# SPDX-License-Identifier: Apache-2.0
"""The changes of a customization as data, and the view extension they make (ARCHITECTURE §6.6).

A customization is a list of operations on the named nodes of a view, applied in order::

    {"op": "add", "node": NODE, "target": ITEM, "position": "before" | "after" | "inside"}
    {"op": "move", "item": ITEM, "target": ITEM, "position": …}
    {"op": "change", "item": ITEM, "set": {"string": "Ref", "invisible": CONDITION, …}}
    {"op": "remove", "item": ITEM}
    {"op": "own", "item": ITEM, "type": "list" | "kanban" | "form"}

An ``ITEM`` is ``{"tag": "field", "name": "email"}`` (no name for what a view has once, like
``sheet``), a ``NODE`` is ``{"tag", "attrs", "children"}``. A ``CONDITION`` is true, false or
``{"when": domain}``; :func:`expression` turns the domain into the expression of views.

**Views inside a view.** An item in a view that a field or a tile holds says where it is:
``{"tag": "field", "name": "quantity", "in": "line_ids/list"}``, one ``field/type`` per level,
``tile:<name>/type`` for a tile of a dashboard. ``own`` puts the view a field shows its lines
with in place, so that the operations after it can change it for this field alone.

**Buttons.** A button (or ``stat_button``, a counter) added here has ``does``, ``groups`` and
``only`` (a condition) beside its looks: they make a ``sys.action``
(:mod:`modora.addons.studio.actions`), which the button in the view names.

:func:`merge` adds operations to a list and keeps it short: changes of one item are one
operation, bringing back what was removed drops the removal, removing what the customization
added drops the addition. ``restore`` is an operation only there: it takes back the changes of
an item. :func:`extension` turns the list into the ``ui.inherit`` tree of a ``sys.view``.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from typing import Any

from modora.exceptions import ValidationError
from modora.ui import Node

__all__ = ["buttons", "describe", "expression", "extension", "item_of", "key_of",
           "literal", "merge"]  # fmt: skip

Operation = dict[str, Any]
Item = dict[str, Any]

POSITIONS = ("before", "after", "inside")
CONDITIONS = frozenset({"invisible", "readonly", "required", "column_invisible", "only"})
LINE_VIEWS = ("list", "kanban", "form")
"""The views a field may hold of its lines."""
TILE_VIEWS = ("graph", "pivot", "list")
BUTTONS = frozenset({"button", "stat_button"})

ADDABLE: dict[str, frozenset[str]] = {
    "form": frozenset({"field", "group", "notebook", "page", "separator", *BUTTONS}),
    "list": frozenset({"field", "button"}),
    "kanban": frozenset({"field"}),
    "search": frozenset({"field", "filter", "group_by", "separator"}),
    "calendar": frozenset({"field"}),
    "pivot": frozenset({"field"}),
    "graph": frozenset({"field"}),
    "dashboard": frozenset({"kpi", "tile"}),
}
"""What the studio adds to each type of view (the types it changes)."""

_FIELD = {"name", "string", "help", "widget", "placeholder", "nolabel", "sum", "avg",
          "optional", "views", "mode", "filter", "role", "interval", "aggregate",
          *CONDITIONS - {"only"}}  # fmt: skip
_TILE = {"name", "string", "model", "domain", "rules", "date"}
ATTRIBUTES: dict[str, frozenset[str]] = {
    "field": frozenset(_FIELD),
    "group": frozenset({"name", "string", "invisible"}),
    "notebook": frozenset({"name", "invisible"}),
    "page": frozenset({"name", "string", "invisible"}),
    "separator": frozenset({"name", "string", "invisible"}),
    "button": frozenset({"name", "string", "help", "icon", "class", "confirm", "invisible",
                         "does", "groups", "only"}),
    "stat_button": frozenset({"name", "string", "help", "icon", "invisible", "does", "groups",
                              "only"}),
    "filter": frozenset({"name", "string", "domain", "rules", "invisible"}),
    "group_by": frozenset({"name", "field", "string", "invisible"}),
    "list": frozenset({"default_order", "editable", "create", "delete"}),
    "kanban": frozenset({"default_order", "default_group_by", "offered"}),
    "calendar": frozenset({"date_start", "date_stop", "all_day", "color", "offered"}),
    "pivot": frozenset({"default_order", "offered"}),
    "graph": frozenset({"type", "stacked", "cumulative", "offered"}),
    "dashboard": frozenset({"string"}),
    "kpi": frozenset({*_TILE, "measure", "aggregate", "period", "good", "icon"}),
    "tile": frozenset({*_TILE, "last", "width"}),
}  # fmt: skip
"""What the studio sets on each kind of node."""
MADE_HERE = frozenset({"does", "groups", "only"})
"""Settings of the buttons added here only: those of a module do what the module says."""
_EDITORS = frozenset({"rules", "offered", *MADE_HERE})  # not in the view
_BOOLEANS = frozenset({"nolabel", "stacked", "cumulative", "offered", "filter", "create",
                       "delete"})  # fmt: skip
_WITHOUT = frozenset({"date_stop", "all_day", "color", "default_group_by", "editable", "measure",
                      "aggregate", "date", "period", "last", "icon"})  # fmt: skip
"""Settings that a change may take off: an empty text."""
_ONCE = frozenset({"header", "stat_buttons"})
"""Parts that are put on a form when something goes into them and it has none."""

_NAME = re.compile(r"[A-Za-z_][\w.-]*\Z")
_PLACE = re.compile(r"(?:tile:)?[A-Za-z_][\w.-]*/[a-z]+(?:/[A-Za-z_][\w.-]*/[a-z]+)*\Z")
_URL = re.compile(r"(?:https?://|/|mailto:|tel:)")
DOES: dict[str, frozenset[str]] = {
    "run": frozenset({"steps", "run_as"}),
    "open": frozenset({"model", "link", "domain", "rules", "views"}),
    "print": frozenset({"report"}),
    "link": frozenset({"url"}),
    "action": frozenset({"action"}),
}
"""What a button may do, and the settings of each."""


def _wrong(message: str) -> ValidationError:
    return ValidationError(message)


# ---------------------------------------------------------------- checking
def _item(value: Any) -> Item:
    if not isinstance(value, Mapping) or not isinstance(value.get("tag"), str):
        raise _wrong("A change names the node it is about.")
    tag, name = value["tag"], value.get("name")
    if not _NAME.match(tag) or (name is not None and not _NAME.match(str(name))):
        raise _wrong("A change names the node it is about.")
    found = {"tag": tag} if name is None else {"tag": tag, "name": str(name)}
    if (place := value.get("in")) is not None:
        if not isinstance(place, str) or not _PLACE.match(place):
            raise _wrong("A change says which field and view its node is in.")
        found["in"] = place
    return found


def _type_at(item: Item, view_type: str) -> str:
    """The type of the view ``item`` is in."""
    return item["in"].rpartition("/")[2] if "in" in item else view_type


def _does(value: Any) -> dict[str, Any]:
    """What a button does, by its shape; :mod:`~modora.addons.studio.actions` checks the rest
    against the models."""
    kind = value.get("kind") if isinstance(value, Mapping) else None
    if kind not in DOES or set(value) - DOES[kind] - {"kind"}:
        raise _wrong("Choose what the button does.")
    if kind == "run":
        steps = value.get("steps")
        if not isinstance(steps, list) or not steps:
            raise _wrong("A button that changes records needs at least one step.")
        for step in steps:
            what = step.get("kind") if isinstance(step, Mapping) else None
            if what == "set_values" and isinstance(step.get("values"), Mapping) and step["values"]:
                continue
            if what == "call_method" and isinstance(step.get("method"), str):
                continue
            raise _wrong("A step sets values, or calls a method made for it.")
        if value.get("run_as", "user") not in ("user", "system"):
            raise _wrong("A button works with the rights of the user, or of the system.")
    elif kind == "open":
        if not isinstance(value.get("model"), str):
            raise _wrong("Choose which records the button opens.")
        if not isinstance(value.get("domain", []), list):
            raise _wrong("The filter of a button is a domain.")
    elif kind == "print" and not isinstance(value.get("report"), str):
        raise _wrong("Choose the report to print.")
    elif kind == "link" and not _URL.match(str(value.get("url") or "")):
        raise _wrong("The address of a button starts with https://, http://, / , mailto: or tel:.")
    elif kind == "action" and type(value.get("action")) is not int:
        raise _wrong("Choose the action to run.")
    return copy.deepcopy(dict(value))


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
        elif key == "does":
            value = _does(value)
        elif key == "groups":
            if not isinstance(value, list) or not all(type(one) is int for one in value):
                raise _wrong("The groups of a button are a list.")
        elif key == "views":
            if not isinstance(value, Mapping):
                raise _wrong("The views of a field are named by their type.")
        elif key == "width":
            if type(value) is not int:
                raise _wrong("The width of a tile is a number of columns.")
        elif key in _BOOLEANS:
            value = bool(value)
        elif not isinstance(value, str):
            raise _wrong(f"{key} is a text.")
        found[key] = copy.deepcopy(value)
    if (role := found.get("role")) and role != "measure" and "aggregate" in found:
        raise _wrong("Only a measure is added up.")
    return found


def _node(value: Any, view_type: str, inside: bool = False) -> dict[str, Any]:
    tag = str(value.get("tag")) if isinstance(value, Mapping) else ""
    if tag not in ADDABLE.get(view_type, ()) or (inside and tag in BUTTONS):
        raise _wrong(f"The studio cannot add this to a {view_type}.")
    children = value.get("children") or []
    if children and tag not in ("group", "notebook", "page", "tile"):
        raise _wrong(f"A {tag} holds nothing.")
    attrs = _attributes(tag, value.get("attrs") or {})
    if tag in BUTTONS and "does" not in attrs:
        raise _wrong("Choose what the button does.")
    if tag == "stat_button" and not (attrs["does"]["kind"] == "open" and attrs["does"].get("link")):
        raise _wrong("A counter counts the records that point at this one.")
    return {
        "tag": tag,
        "attrs": attrs,
        "children": [
            _view(child) if tag == "tile" else _node(child, view_type, True) for child in children
        ],
    }


def _view(value: Any) -> dict[str, Any]:
    """The view in a tile."""
    tag = value.get("tag") if isinstance(value, Mapping) else None
    if tag not in TILE_VIEWS:
        raise _wrong("A tile shows a chart, a pivot table or a list.")
    return {
        "tag": tag,
        "attrs": _attributes(tag, value.get("attrs") or {}),
        "children": [_node(child, tag, True) for child in value.get("children") or []],
    }


def _checked(operation: Any, view_type: str) -> Operation:
    if not isinstance(operation, Mapping):
        raise _wrong("A change is an object.")
    kind = operation.get("op")
    if kind in ("add", "move"):
        position = operation.get("position")
        if position not in POSITIONS:
            raise _wrong("A change goes before, after or inside a node.")
        target = _item(operation.get("target"))
        found: Operation = {"op": kind, "target": target, "position": position}
        if position != "inside" and "name" not in target and target["tag"] in ADDABLE:
            raise _wrong("Nothing goes beside a whole view.")
        if kind == "add":
            found["node"] = _node(operation.get("node"), _type_at(target, view_type))
        else:
            found["item"] = _item(operation.get("item"))
            if found["item"] == target:
                raise _wrong("A node cannot be moved beside itself.")
            if found["item"].get("in") != target.get("in"):
                raise _wrong("A node stays in the view it is in.")
        return found
    if kind == "change":
        item = _item(operation.get("item"))
        return {"op": "change", "item": item,
                "set": _attributes(item["tag"], operation.get("set"), clearing=True)}  # fmt: skip
    if kind == "own":
        item = _item(operation.get("item"))
        if item["tag"] != "field" or operation.get("type") not in LINE_VIEWS:
            raise _wrong("Only a field with lines has a view of its own for them.")
        return {"op": "own", "item": item, "type": operation["type"]}
    if kind in ("remove", "restore"):
        return {"op": kind, "item": _item(operation.get("item"))}
    raise _wrong(f"Unknown change {kind!r}.")


# ---------------------------------------------------------------- merging
def item_of(operation: Mapping[str, Any]) -> Item:
    """The item an operation is about; for one that adds a node, what the node is then."""
    if operation["op"] != "add":
        return operation["item"]
    node, place = operation["node"], operation["target"].get("in")
    found = {"tag": node["tag"]}
    if (name := node["attrs"].get("name")) is not None:
        found["name"] = name
    if place is not None:
        found["in"] = place
    return found


def key_of(item: Mapping[str, Any]) -> str:
    """``item`` as a key, as the client writes it: ``line_ids/list>field:quantity``."""
    place = f"{item['in']}>" if "in" in item else ""
    return f"{place}{item['tag']}:{item.get('name', '')}"


def _within(item: Item) -> tuple[str, ...]:
    """How the places inside ``item`` start."""
    before = f"{item['in']}/" if "in" in item else ""
    if "name" not in item:  # a view in place: line_ids/list
        return (f"{before[:-1]}",) if before else ()
    return (f"{before}{'tile:' if item['tag'] == 'tile' else ''}{item['name']}/",)


def _inside(operation: Operation, item: Item) -> bool:
    """Whether ``operation`` is about something in a view that ``item`` holds."""
    places = [one["in"] for one in (operation.get("item"), operation.get("target"))
              if one and "in" in one]  # fmt: skip
    return any(f"{place}/".startswith(_within(item)) for place in places)


def buttons(operations: Iterable[Operation]) -> dict[str, dict[str, Any]]:
    """The buttons and counters that ``operations`` add, with their settings, by name."""
    return {operation["node"]["attrs"]["name"]: operation["node"]["attrs"]
            for operation in operations
            if operation["op"] == "add" and operation["node"]["tag"] in BUTTONS}  # fmt: skip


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
    if "name" not in node["attrs"] and "name" in ATTRIBUTES[node["tag"]]:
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
        if operation["op"] == kind and item_of(operation) == item:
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
    the nodes the modules' own view has (:func:`key_of`); adding a field among them moves it."""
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
    item = item_of(operation)
    removed = _find(found, "remove", item) if "name" in item else None
    if removed is not None or (item["tag"] == "field" and key_of(item) in shown):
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
        if values.keys() & MADE_HERE:
            raise _wrong("What this button does is for its module to say. Add one of your own.")
        index = _find(found, "change", item)
        if index is None:
            found.append({"op": "change", "item": item, "set": {}})
            index = len(found) - 1
        attrs = found[index]["set"]
    for key, value in values.items():
        if value is None or (value == "" and added is not None):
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
            and not _inside(o, item)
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
    if "name" not in item and "in" in item:  # the view of a field, or a tile, as a whole
        field, _, type_ = item["in"].rpartition("/")
        found[:] = [
            o for o in found
            if not _inside(o, item) and not (o["op"] == "own" and o["type"] == type_
                                             and _within(o["item"])[0] == f"{field}/")
        ]  # fmt: skip
        return
    found[:] = [o for o in found if o["op"] not in ("move", "change") or o["item"] != item]


def _merge_own(found: list[Operation], operation: Operation) -> None:
    if operation not in found:
        found.append(operation)


_MERGE = {
    "own": _merge_own,
    "move": _merge_move,
    "change": _merge_change,
    "remove": _merge_remove,
    "restore": _merge_restore,
}


# ---------------------------------------------------------------- the extension
def _selector(item: Mapping[str, Any]) -> str:
    """The selector of ``item``: the one ``ui.after(ui.field(name), …)`` makes, after those of
    the views it is in."""
    path, fields = "", 0

    def among(count: int) -> str:
        return "[not(ancestor::field)]" if not count else f"[count(ancestor::field)={count}]"

    parts = item["in"].split("/") if "in" in item else []
    for holder, type_ in zip(parts[::2], parts[1::2], strict=True):
        tag, name = ("tile", holder[5:]) if holder.startswith("tile:") else ("field", holder)
        path += f"//{tag}[@name='{name}']{among(fields)}/{type_}"
        fields += tag == "field"
    if parts and "name" not in item and item["tag"] == parts[-1]:
        return path  # the view itself
    name = f"[@name='{item['name']}']" if "name" in item else ""
    return f"{path}//{item['tag']}{name}{among(fields)}"


def _stored(attrs: Mapping[str, Any], action: str | None = None) -> dict[str, Any]:
    """Attributes as views store them: conditions as expressions, without the editor's own;
    ``action``: the one a button of the studio names."""
    found = {
        key: expression(value["when"]) if key in CONDITIONS and isinstance(value, Mapping)
        else None if value == "" and key in _WITHOUT
        else value
        for key, value in attrs.items() if key not in _EDITORS
    }  # fmt: skip
    only = attrs.get("only")
    if isinstance(only, Mapping):
        hidden = f"not ({expression(only['when'])})"
        others = found.get("invisible")
        found["invisible"] = (
            others is True or (hidden if not others else f"({others}) or {hidden}")
        )  # fmt: skip
    if action is not None:
        found |= {"type": "action", "action": action}
    if model := attrs.get("model"):  # a click on a tile lists what is behind it
        found["action"] = f"model-{model}"
    return found


def _build(node: Mapping[str, Any], actions: Mapping[str, str]) -> Node:
    tag, attrs = node["tag"], node["attrs"]
    action = actions.get(attrs.get("name", ""), "action-1") if tag in BUTTONS else None
    stored = _stored(attrs, action)
    if tag == "stat_button":
        stored["counts"] = True
    return Node(tag, stored, [_build(child, actions) for child in node["children"]])


def _outer(arch: Node) -> Iterator[Node]:
    yield arch
    if arch.tag != "field":
        for child in arch.children:
            yield from _outer(child)


def _missing(operations: Iterable[Operation], arch: Node) -> Iterator[Node]:
    """The changes that put on ``arch`` the parts something goes into (``header``, …)."""
    there = {node.tag for node in _outer(arch)}
    for operation in operations:
        target = operation.get("target") or {}
        tag = target.get("tag")
        if tag not in _ONCE or tag in there or "in" in target:
            continue
        there.add(tag)
        place = (
            {"expr": _selector({"tag": "sheet"}),
             "position": "before" if tag == "header" else "inside"}
            if "sheet" in there or tag == "stat_buttons"
            else {"expr": _selector({"tag": "form"}), "position": "inside"}
        )  # fmt: skip
        yield Node("xpath", place, [Node(tag)])


def extension(
    operations: Iterable[Operation],
    arch: Node | None = None,
    actions: Mapping[str, str] | None = None,
    own: Callable[[Item, str], Node | None] | None = None,
) -> Node:
    """The ``ui.inherit`` tree that makes ``operations`` on the view ``arch``. ``actions``: the
    actions of the buttons, by the buttons' names (a placeholder without them); ``own`` gives
    the view of a field's lines to put in place, or nothing when it has one."""
    operations = list(operations)
    actions = actions or {}
    changes: list[Node] = list(_missing(operations, arch)) if arch is not None else []
    for operation in operations:
        kind = operation["op"]
        if kind == "own":
            view = own(operation["item"], operation["type"]) if own else None
            if view is not None:
                changes.append(Node("xpath", {"expr": _selector(operation["item"]),
                                              "position": "inside"}, [view]))  # fmt: skip
            continue
        if kind in ("add", "move"):
            expr, position = _selector(operation["target"]), operation["position"]
            put = (
                _build(operation["node"], actions) if kind == "add"
                else Node("move", {"expr": _selector(operation["item"])})
            )  # fmt: skip
            changes.append(Node("xpath", {"expr": expr, "position": position}, [put]))
        elif kind == "change":
            if not operation["set"].keys() - _EDITORS:
                continue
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
    item = item_of(operation)
    label = operation["node"]["attrs"].get("string") if operation["op"] == "add" else None
    parts = (operation["op"], operation.get("type"), item["tag"], label or item.get("name"),
             f"({item['in']})" if "in" in item else None)  # fmt: skip
    return " ".join(str(part) for part in parts if part)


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
