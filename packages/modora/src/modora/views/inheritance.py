# SPDX-License-Identifier: Apache-2.0
"""View inheritance: apply ``ui.inherit`` changes to an architecture (ARCHITECTURE §6.3).

Each change is an ``xpath`` node with an XPath ``expr`` that must select exactly one node,
a ``position`` (``before``, ``after``, ``inside``, ``replace``, ``attributes``) and the nodes
to put there (or, for ``attributes``, the ``set`` attributes; null takes one off). The selectors that
``ui.before``/``after``/``inside``/``replace``/``attributes`` generate are matched in Python;
any other XPath runs on an lxml copy of the tree.

:func:`combine` assembles a primary view from stored view rows: its own architecture (or,
for a primary view with a parent, the parent's combined one with its changes applied), then
every extension of it in ``(priority, id)`` order, each followed by its own extensions, and
last the changes made in the client (``custom`` rows).
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from modora.orm.client import custom_field_nodes, placed_fields
from modora.tools import json as fast_json
from modora.ui import POSITIONS, Node
from modora.views.validation import KnownViews, ViewError, validate

if TYPE_CHECKING:
    from modora.orm.models import BaseModel

__all__ = [
    "InheritanceError",
    "ViewRow",
    "apply_changes",
    "check_changes",
    "combine",
    "named_views",
    "with_custom_fields",
]

_KEY = "_n"  # attribute holding a node's index on the lxml copy


class InheritanceError(ViewError):
    """A change of an inheriting view cannot be applied."""


def check_changes(arch: Node, view: str) -> None:
    """Check the shape of an inheriting view's architecture (``ui.inherit`` of changes)."""
    if arch.tag != "inherit" or arch.attrs:
        raise InheritanceError(f"{view}: an inheriting view returns ui.inherit(...)")
    for change in arch.children:
        position = change.attrs.get("position")
        if change.tag != "xpath" or not isinstance(change.attrs.get("expr"), str):
            raise InheritanceError(f"{view}: ui.inherit() holds xpath changes")
        if position not in POSITIONS:
            raise InheritanceError(f"{view}: unknown position {position!r}")
        if position == "attributes":
            if change.children or not isinstance(change.attrs.get("set"), dict):
                raise InheritanceError(f"{view}: an attributes change sets attributes only")
        elif "set" in change.attrs:
            raise InheritanceError(f"{view}: only attributes changes set attributes")
        if position != "replace" and position != "attributes" and not change.children:
            raise InheritanceError(f"{view}: a {position} change needs nodes")
        for child in change.children:
            if child.tag == "move" and (
                position == "replace" or child.children
                or not isinstance(child.attrs.get("expr"), str)
            ):  # fmt: skip
                raise InheritanceError(f"{view}: ui.move() goes before, after or inside a node")


def _text(value: Any) -> str:
    return value if isinstance(value, str) else fast_json.dumps(value).decode()


# The selectors ui.before/after/inside/replace/attributes and the studio generate are matched
# in Python; other XPath expressions need lxml, which is imported only then (it enables the
# GIL on free-threaded builds). A step selects a node outside subviews, or below ``n`` fields;
# ``/list`` after it is the view that the node holds.
_STEP = (
    r"//([A-Za-z_][\w-]*)(?:\[@(name|for)='([^']*)'\])?"
    r"\[(?:not\(ancestor::field\)|count\(ancestor::field\)=([0-9]+))\](?:/([a-z]+))?"
)
_SIMPLE = re.compile(rf"(?:{_STEP})+\Z")
_STEPS = re.compile(_STEP)


class _Tree:
    def __init__(self, root: Node) -> None:
        self.root = root
        self.parents: dict[int, Node] = {}
        self.register(root)
        self._xml: tuple[Any, list[Node]] | None = None  # lxml copy, built on demand

    def register(self, node: Node) -> None:
        for child in node.children:
            self.parents[id(child)] = node
            self.register(child)

    # ---- finding
    def find(self, expr: str, view: str) -> Node:
        found = self._match(expr) if _SIMPLE.match(expr) else self._xpath(expr, view)
        if len(found) != 1:
            what = "no node" if not found else f"{len(found)} nodes"
            raise InheritanceError(f"{view}: xpath {expr!r} matches {what} (it must match one)")
        return found[0]

    def _match(self, expr: str) -> list[Node]:
        found = [self.root]
        for number, (tag, key, value, count, inner) in enumerate(_STEPS.findall(expr)):
            wanted = int(count or 0)
            found = [
                node for start in found
                for node, fields in self._below(start, wanted, itself=number == 0)
                if fields == wanted and node.tag == tag
                and (not key or node.attrs.get(key) == value)
            ]  # fmt: skip
            if inner:
                found = [child for node in found for child in node.children if child.tag == inner]
        return found

    def _below(self, start: Node, most: int, *, itself: bool) -> Iterator[tuple[Node, int]]:
        """The nodes below ``start`` (``itself`` too) that at most ``most`` fields hold, each
        with their number."""

        def walk(node: Node, fields: int) -> Iterator[tuple[Node, int]]:
            yield node, fields
            fields += node.tag == "field"
            if fields <= most:
                for child in node.children:
                    yield from walk(child, fields)

        found = walk(start, self._fields_above(start))
        if not itself:
            next(found)
        yield from found

    def _fields_above(self, node: Node) -> int:
        above, fields = self.parents.get(id(node)), 0
        while above is not None:
            fields += above.tag == "field"
            above = self.parents.get(id(above))
        return fields

    def _xpath(self, expr: str, view: str) -> list[Node]:
        from lxml import etree  # pyright: ignore[reportAttributeAccessIssue]

        if self._xml is None:
            nodes: list[Node] = []

            def build(node: Node) -> Any:
                attrs = {k: _text(v) for k, v in node.attrs.items()}
                element = etree.Element(node.tag, attrs)
                element.set(_KEY, str(len(nodes)))
                nodes.append(node)
                for child in node.children:
                    element.append(build(child))
                return element

            self._xml = (etree.ElementTree(build(self.root)), nodes)
        document, nodes = self._xml
        try:
            result = document.xpath(expr)
        except etree.XPathError as error:
            raise InheritanceError(f"{view}: invalid xpath {expr!r}: {error}") from None
        items = result if isinstance(result, list) else []
        return [nodes[int(e.get(_KEY))] for e in items if isinstance(e, etree._Element)]

    # ---- changing
    def take(self, expr: str, target: Node, view: str) -> Node:
        """The node ``expr`` selects, taken out of the tree to be put at ``target``."""
        node = self.find(expr, view)
        self._xml = None
        parent = self.parents.get(id(node))
        above: Node | None = target
        while above is not None:
            if above is node:
                raise InheritanceError(f"{view}: a node cannot be moved into or beside itself")
            above = self.parents.get(id(above))
        if parent is None:
            raise InheritanceError(f"{view}: the root node cannot be moved")
        parent.children[:] = [child for child in parent.children if child is not node]
        return node

    def apply(self, change: Node, view: str) -> None:
        expr, position = change.attrs["expr"], change.attrs["position"]
        target = self.find(expr, view)
        self._xml = None
        if position == "attributes":
            values = {**target.attrs, **change.attrs["set"]}
            target.attrs = {name: value for name, value in values.items() if value is not None}
            return
        new = [
            self.take(child.attrs["expr"], target, view)
            if child.tag == "move"
            else Node.from_json(child.to_json())  # a fresh copy
            for child in change.children
        ]
        for node in new:
            self.register(node)
        if position == "inside":
            target.children.extend(new)
            for node in new:
                self.parents[id(node)] = target
            return
        parent = self.parents.get(id(target))
        if parent is None:
            if position != "replace" or len(new) != 1 or new[0].tag != target.tag:
                raise InheritanceError(
                    f"{view}: the root node can only be replaced by one <{target.tag}>"
                )
            self.root = new[0]
            return
        index = next(i for i, child in enumerate(parent.children) if child is target)
        if position == "after":
            index += 1
        elif position == "replace":
            del parent.children[index]
        parent.children[index:index] = new
        for node in new:
            self.parents[id(node)] = parent


def apply_changes(arch: Node, changes: Node, view: str) -> Node:
    """``arch`` (modified in place) with the changes of the ``ui.inherit`` tree ``changes``
    applied; returns the root, which a ``replace`` of the root changes."""
    tree = _Tree(arch)
    for change in changes.children:
        tree.apply(change, view)
    return tree.root


@dataclass(frozen=True, slots=True)
class ViewRow:
    """The stored data :func:`combine` needs about one view."""

    id: int
    name: str
    type: str
    arch: Mapping[str, Any]
    inherit_id: int | None
    mode: str
    priority: int
    custom: bool = False
    """Changes made in the client (:func:`combine` applies them last)."""


def named_views(arch: Mapping[str, Any]) -> Iterator[str]:
    """The external ids of the views that fields of ``arch`` name, in a view or in the changes
    of an extension."""
    attrs = arch["attrs"]
    for holder in (attrs, attrs.get("set") or {}):
        names = holder.get("views")
        if isinstance(names, Mapping):
            yield from (name for name in names.values() if isinstance(name, str))
    for child in arch["children"]:
        yield from named_views(child)


def with_custom_fields(arch: Node, model: type[BaseModel]) -> Node:
    """``arch`` with the custom fields ``ui.custom_fields()`` stands for in its place, so
    changes made in the client can name them. The placeholders of subviews stay."""
    placed = placed_fields(arch.to_json())

    def children(node: Node) -> list[Node]:
        found: list[Node] = []
        for child in node.children:
            if child.tag == "custom_fields":
                nodes = custom_field_nodes(model, node.tag, placed)
                found += [Node.from_json(json) for json in nodes]
            elif child.tag == "field":
                found.append(child)
            else:
                found.append(Node(child.tag, child.attrs, children(child)))
        return found

    return Node(arch.tag, arch.attrs, children(arch))


def combine(
    views: Mapping[int, ViewRow],
    view_id: int,
    model: type[BaseModel] | None = None,
    *,
    broken: list[tuple[ViewRow, str]] | None = None,
    known: KnownViews | None = None,
) -> Node:
    """The combined architecture of the primary view ``view_id`` among ``views`` (the active
    views of its model); validated against the registry class ``model`` when given.

    The ``custom`` extensions of the view itself come after those of every module. One that
    does not fit never breaks the view: it is left out, and added to ``broken`` with the
    reason. The views its fields name must be among ``known``, when given."""
    root = views[view_id]
    if root.mode != "primary":
        raise InheritanceError(f"{root.name}: an extension view is combined with its parent")
    children: dict[int, list[ViewRow]] = {}
    for row in views.values():
        if row.mode == "extension" and row.inherit_id is not None and not row.custom:
            children.setdefault(row.inherit_id, []).append(row)
    for rows in children.values():
        rows.sort(key=lambda r: (r.priority, r.id))
    steps: list[ViewRow] = []  # the views whose changes apply, in order

    def extensions(row: ViewRow, seen: set[int]) -> None:
        for child in children.get(row.id, ()):
            if child.id in seen:
                raise InheritanceError(f"{child.name}: circular view inheritance")
            steps.append(child)
            extensions(child, seen | {child.id})

    def primary(row: ViewRow, seen: set[int]) -> Mapping[str, Any]:
        """The architecture the chain starts from; the steps get the rows' changes."""
        if row.inherit_id is None:
            base = row.arch
        else:
            parent = views.get(row.inherit_id)
            if parent is None or row.inherit_id in seen:
                raise InheritanceError(f"{row.name}: its parent view is missing or circular")
            base = primary(parent, seen | {row.inherit_id})
            steps.append(row)
        extensions(row, seen | {row.id})
        return base

    base = primary(root, {root.id})
    arch = Node.from_json(base)
    for row in steps:
        arch = apply_changes(arch, Node.from_json(row.arch), row.name)
    if model is not None:
        try:
            validate(arch, model, root.type, view=root.name, views=known)
        except ViewError as error:
            raise _blame(base, root, steps, model, known) or error from None
    custom = [row for row in views.values() if row.custom and row.inherit_id == view_id]
    if custom and model is not None:
        arch = with_custom_fields(arch, model)
    for row in sorted(custom, key=lambda r: (r.priority, r.id)):
        try:
            changed = apply_changes(
                Node.from_json(arch.to_json()), Node.from_json(row.arch), row.name
            )
            if model is not None:
                validate(changed, model, root.type, view=root.name)
        except ViewError as error:
            if broken is not None:
                broken.append((row, str(error)))
        else:
            arch = changed
    return arch


def _blame(
    base: Mapping[str, Any],
    root: ViewRow,
    steps: list[ViewRow],
    model: type[BaseModel],
    known: KnownViews | None,
) -> ViewError | None:
    """The error of the first change after which the view no longer validates."""
    arch = Node.from_json(base)
    for row in steps:
        arch = apply_changes(arch, Node.from_json(row.arch), row.name)
        try:
            validate(arch, model, root.type, view=root.name, views=known)
        except ViewError as error:
            return ViewError(f"{error} (after the changes of {row.name})")
    return None
