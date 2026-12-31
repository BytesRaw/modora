# SPDX-License-Identifier: Apache-2.0
"""Builders for view architectures (ARCHITECTURE §6.2).

A view is a tree of :class:`Node` objects, each a tag, attributes and children, built by the
functions of this module inside ``@view`` methods::

    from modora import ui

    ui.form(
        ui.sheet(
            ui.group(ui.field("name"), ui.field("customer_id"), name="main"),
            ui.notebook(ui.page("Lines", ui.field("line_ids"), name="lines")),
        ),
    )

Keyword arguments become attributes. A trailing underscore is dropped (``class_="btn-primary"``
→ ``class``) and ``None`` values are left out. Attribute values are JSON values: strings,
numbers, booleans, lists (tuples become lists) and objects with string keys. The tree's JSON
form, :meth:`Node.to_json`, is the architecture the web client receives:
``{"tag": "form", "attrs": {...}, "children": [...]}``.

Which tags and attributes a view may use is checked by :func:`modora.views.validate`.
"""

from __future__ import annotations

import builtins
from collections.abc import Iterator, Mapping
from typing import Any

__all__ = [
    "POSITIONS",
    "Node",
    "activity",
    "after",
    "attributes",
    "before",
    "button",
    "calendar",
    "chatter",
    "custom_fields",
    "dashboard",
    "div",
    "field",
    "filter",
    "form",
    "graph",
    "group",
    "group_by",
    "header",
    "inherit",
    "inside",
    "kanban",
    "kpi",
    "label",
    "list",
    "move",
    "notebook",
    "page",
    "pivot",
    "replace",
    "search",
    "separator",
    "sheet",
    "tile",
    "xpath",
]


def _value(value: Any, where: str) -> Any:
    if value is None or isinstance(value, str | bool | int | float):
        return value
    if isinstance(value, builtins.list | tuple):
        return [_value(item, where) for item in value]
    if isinstance(value, Mapping):
        result = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(f"{where}: object keys must be strings, not {key!r}")
            result[key] = _value(item, where)
        return result
    raise TypeError(f"{where}: {value!r} is not a JSON value")


def _attrs(tag: str, attrs: Mapping[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in attrs.items():
        name = key[:-1] if key.endswith("_") else key
        if value is not None:
            result[name] = _value(value, f"<{tag} {name}>")
    return result


class Node:
    """One element of a view architecture: ``tag``, ``attrs`` and ``children``.

    Calling a node with more nodes returns a copy with them appended, so containers can be
    written as ``ui.page("Lines", name="lines")(ui.field("line_ids"))``.
    """

    __slots__ = ("attrs", "children", "tag")

    def __init__(
        self, tag: str, attrs: Mapping[str, Any] | None = None, children: Any = ()
    ) -> None:
        self.tag = tag
        self.attrs: dict[str, Any] = _attrs(tag, attrs or {})
        self.children: builtins.list[Node] = []
        for child in children:
            if not isinstance(child, Node):
                raise TypeError(f"<{tag}>: children must be ui nodes, not {child!r}")
            self.children.append(child)

    def __call__(self, *children: Node) -> Node:
        return Node(self.tag, self.attrs, [*self.children, *children])

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Node):
            return NotImplemented
        return (self.tag, self.attrs, self.children) == (other.tag, other.attrs, other.children)

    __hash__ = None  # type: ignore[assignment]  # mutable

    def __repr__(self) -> str:
        attrs = "".join(f" {k}={v!r}" for k, v in self.attrs.items())
        inner = f"…{len(self.children)}" if self.children else ""
        return f"<{self.tag}{attrs}>{inner}"

    def iter(self) -> Iterator[Node]:
        """This node and its descendants, depth first."""
        yield self
        for child in self.children:
            yield from child.iter()

    def to_json(self) -> dict[str, Any]:
        """The ``{"tag", "attrs", "children"}`` form of the tree."""
        return {
            "tag": self.tag,
            "attrs": dict(self.attrs),
            "children": [child.to_json() for child in self.children],
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> Node:
        """The tree of a :meth:`to_json` result."""
        return cls(
            data["tag"],
            data.get("attrs") or {},
            [cls.from_json(child) for child in data.get("children") or ()],
        )


# ---------------------------------------------------------------- views
def list(*children: Node, **attrs: Any) -> Node:
    """A list view: ``field`` columns and ``button`` actions on each row.

    Attributes: ``string``, ``editable`` (``"top"``/``"bottom"``: edit rows in place),
    ``default_order``, ``create``, ``delete``, ``limit``, ``parent`` (for a view of lines: the
    model of the records that have them, so conditions may use ``parent.<field>``) and
    ``text_rows`` (for a view of lines: those that hold a text across the table, as
    ``{"by": "kind", "text": "description", "headings": ["section"], "notes": ["note"]}``, where
    ``by`` is a selection field and ``text`` the field that holds it, both in the list; the user
    adds them beside the lines).
    """
    return Node("list", attrs, children)


def form(*children: Node, **attrs: Any) -> Node:
    """A form view: an optional ``header``, then a ``sheet`` (or fields and layout nodes).

    Attributes: ``string`` (the title of a new record, by default "New"), ``create`` (``False``:
    a new record has no save bar, only the form's own buttons), ``edit``, ``delete``,
    ``settings`` (a settings page: always a new record of a transient model, applied by its ``execute`` method on save, with
    the sheet's titled groups as sections) and ``parent`` (the form of a line: the model of the
    record it is in, so conditions may use ``parent.<field>``; opened alone they see nothing).
    """
    return Node("form", attrs, children)


def search(*children: Node, **attrs: Any) -> Node:
    """A search view: searchable ``field`` nodes, predefined ``filter`` and ``group_by``."""
    return Node("search", attrs, children)


def kanban(*children: Node, **attrs: Any) -> Node:
    """A kanban view; its children are the layout of one card.

    Attributes: ``string``, ``default_group_by``, ``default_order``, ``create``, ``limit``
    (cards per page of a column), ``sum`` (a number field totalled on each column,
    or a list of them),
    ``progress`` (a selection field shown as a bar on each column) and ``quick_create=False``
    (no new cards from the columns).
    """
    return Node("kanban", attrs, children)


def pivot(*children: Node, **attrs: Any) -> Node:
    """A pivot table: groupings on both axes, measures in the cells. Its children are
    ``field`` nodes with a ``role``: ``"row"`` (the default) and ``"column"`` group (dates
    by ``interval``: ``"year"``, ``"quarter"``, ``"month"``, the default, ``"week"`` or
    ``"day"``), ``"measure"`` totals a stored number (``aggregate``: ``"sum"``, the default,
    ``"avg"``, ``"min"`` or ``"max"``); without a measure the records are counted::

        ui.pivot(
            ui.field("customer_id"),
            ui.field("date", role="column", interval="month"),
            ui.field("amount_total", role="measure"),
        )

    Attributes: ``string``, ``default_order`` (a measure, ``"amount_total desc"``: how the
    rows are sorted by their totals), ``limit`` (in a dashboard's tile: only so many rows, the
    first in ``default_order``; the database leaves out the others).
    """
    return Node("pivot", attrs, children)


def graph(*children: Node, **attrs: Any) -> Node:
    """A chart of groups: ``field`` nodes with ``role="group"`` (the default: the first is
    the axis, a second one makes the series) and ``role="measure"``, with the ``interval``
    and ``aggregate`` of :func:`pivot`. Without a second group, several measures are drawn
    side by side.

    Attributes: ``string``, ``type`` (``"bar"``, the default, ``"line"`` or ``"pie"``),
    ``stacked`` (bars; true unless set to ``False``), ``cumulative`` (running totals).
    """
    return Node("graph", attrs, children)


def calendar(*children: Node, **attrs: Any) -> Node:
    """Records on the days (and hours) they happen. ``date_start`` names the date or datetime
    field they begin with, ``date_stop`` (same type) the one they end with, which makes them
    resizable; without it they are drawn an hour long, or on their day. ``all_day`` names a
    Boolean field of records that take whole days: their datetimes are the first and last day
    at midnight UTC, the same day in every time zone. The children are the ``field`` nodes
    shown for a record; those with ``filter=True`` are offered as filters above the calendar
    (people, kinds)::

        ui.calendar(
            ui.field("user_id", filter=True),
            ui.field("place"),
            date_start="start", date_stop="stop", all_day="all_day", color="user_id",
        )

    Attributes: ``string``, ``date_start`` (required), ``date_stop``, ``all_day``, ``color``
    (a Many2one, selection, integer or Boolean field), ``mode`` (``"month"``, the default,
    ``"week"`` or ``"day"``), ``quick_create`` (a name is enough for a new record; ``False``
    opens the form), ``create``, ``edit``, ``delete``, ``limit``.
    """
    return Node("calendar", attrs, children)


def activity(*children: Node, **attrs: Any) -> Node:
    """What there is to do about the records of a model with a ``mail.thread``: a row per
    record with activities, a column per kind of activity, the most urgent records first.
    The children are the ``field`` nodes shown under a record's name. Attributes:
    ``string``, ``limit`` (records per page)."""
    return Node("activity", attrs, children)


def dashboard(*children: Node, **attrs: Any) -> Node:
    """Numbers, charts and short lists on one page, of this model and others: ``kpi`` and
    ``tile`` nodes. Each reads its records with one query, all at the same time. An app
    whose first menu opens a dashboard has it as its home::

        ui.dashboard(
            ui.kpi("Revenue", measure="amount_total", date="date", period="month"),
            ui.kpi("To deliver", domain=[("state", "=", "confirmed")]),
            ui.tile("Revenue by month",
                    ui.graph(ui.field("date"), ui.field("amount_total", role="measure")),
                    date="date", last="12 months", width=2),
            ui.tile("Largest orders",
                    ui.list(ui.field("name"), ui.field("amount_total"), limit=5,
                            default_order="amount_total desc")),
        )
    """
    return Node("dashboard", attrs, children)


def kpi(string: str, **attrs: Any) -> Node:
    """One number of a dashboard: an ``aggregate`` (``"sum"``, the default, ``"avg"``,
    ``"min"`` or ``"max"``) of the field ``measure``, or without one the number of records.
    With ``date`` (a date or datetime field) it is that of the running ``period`` (``"day"``,
    ``"week"``, ``"month"``, the default, ``"quarter"`` or ``"year"``), compared with the same
    stretch of the period before.

    Attributes: ``name``, ``model`` (default: the view's), ``domain``, ``measure``,
    ``aggregate``, ``date``, ``period``, ``good`` (``"up"``, the default, or ``"down"`` when
    less is better), ``icon``, ``action`` (external id of the action that lists the records).
    """
    return Node("kpi", {"string": string, **attrs})


def tile(string: str, *children: Node, **attrs: Any) -> Node:
    """A view on a dashboard: one ``graph``, ``pivot`` or ``list`` under a title.

    Attributes: ``name``, ``model`` (default: the view's), ``domain``, ``date`` and ``last``
    (``"30 days"``, ``"12 months"``: the records of that field's last days, weeks, months,
    quarters or years, the running one included), ``width`` (1 to 4 columns), ``action``
    (external id of the action that shows more).
    """
    return Node("tile", {"string": string, **attrs}, children)


# ---------------------------------------------------------------- content
def field(name: str, *children: Node, **attrs: Any) -> Node:
    """A field of the view's model. The children of a One2many or Many2many field are the
    views (``ui.list``, ``ui.form``, ``ui.kanban``) used to show its records; ``views``
    names views that exist (``{"form": "shop.line_form"}``), and ``mode`` which of list and
    kanban show, the first at once (``"list,kanban"``). A view in place wins over a named
    one, and a type without either shows the default view of the related model.

    Common attributes: ``string``, ``widget``, ``options``, ``invisible``, ``readonly``,
    ``required``, ``domain``, ``context``, ``help``, ``placeholder``; ``nolabel`` in forms;
    ``sum``/``avg`` (the label of a total), ``optional`` (``"show"``/``"hide"``) and
    ``column_invisible`` in lists; ``operator`` and ``filter_domain`` in search views.
    """
    return Node("field", {"name": name, **attrs}, children)


def button(name: str, **attrs: Any) -> Node:
    """A button. With ``type="object"`` (the default) ``name`` is a public method of the
    model, called on the record; with ``type="action"`` it is the external id of an action,
    unless ``action`` gives that and ``name`` is only a name. An action on records (type
    ``server``) runs on the record; the others open with its id as ``active_id``. A user who is
    not offered the action (its ``group_ids``) does not get the button.

    Attributes: ``string``, ``type``, ``action``, ``class_``, ``icon``, ``invisible``,
    ``context``, ``confirm`` (a question asked first).
    """
    return Node("button", {"name": name, **attrs})


def header(*children: Node, **attrs: Any) -> Node:
    """The bar above a form's sheet: buttons and a status field."""
    return Node("header", attrs, children)


def sheet(*children: Node, **attrs: Any) -> Node:
    """The main area of a form."""
    return Node("sheet", attrs, children)


def stat_buttons(*children: Node, **attrs: Any) -> Node:
    """The row of related-record buttons at the top of a form's sheet: ``stat_button`` nodes.
    A form has at most one; other modules add theirs with
    ``ui.inside(ui.stat_buttons(), ui.stat_button(...))``."""
    return Node("stat_buttons", attrs, children)


def stat_button(name: str, **attrs: Any) -> Node:
    """A related-record button: an icon, a count and a label, inside ``stat_buttons``. Like
    ``button``, ``name`` is a public method (``type="object"``, the default) or the external id
    of an action (``type="action"``); an action opened from a form gets the record's id as
    ``active_id`` in its domain and context.

    Attributes: ``string`` (the label), ``count`` (a field of the model shown as the number),
    ``counts`` (instead of ``count``, with an action: the number of records it lists for this one),
    ``action`` (the external id of the action, when ``name`` is a name of the button's own),
    ``icon`` (an icon name: ``users``, ``cart``, ``doc``…), ``type``, ``invisible``,
    ``context``, ``help``.
    """
    return Node("stat_button", {"name": name, **attrs})


def chatter(**attrs: Any) -> Node:
    """The discussion of a form's record (messages, followers, activities): a direct child of
    ``form``, after the sheet, on models with the ``mail.thread`` mixin."""
    return Node("chatter", attrs)


def custom_fields(**attrs: Any) -> Node:
    """Where the model's custom fields (``sys.custom_field``) show: the rows of a form group,
    the last columns of a list (``optional="show"``), or search fields and group-bys of a
    search view. Replaced by one ``field`` node per custom field when the view is served."""
    return Node("custom_fields", attrs)


def group(*children: Node, **attrs: Any) -> Node:
    """Fields with their labels in columns; groups nest (``string``, ``col``, ``name``)."""
    return Node("group", attrs, children)


def notebook(*children: Node, **attrs: Any) -> Node:
    """Tabs: its children are ``page`` nodes."""
    return Node("notebook", attrs, children)


def page(string: str, *children: Node, **attrs: Any) -> Node:
    """One tab of a ``notebook``, titled ``string``."""
    return Node("page", {"string": string, **attrs}, children)


def separator(string: str | None = None, **attrs: Any) -> Node:
    """A horizontal rule, with an optional title."""
    return Node("separator", {"string": string, **attrs})


def label(for_: str, **attrs: Any) -> Node:
    """The label of field ``for_``, placed apart from the field (``string`` overrides it)."""
    return Node("label", {"for": for_, **attrs})


def div(*children: Node, **attrs: Any) -> Node:
    """A plain container for layout (``class_``)."""
    return Node("div", attrs, children)


# ---------------------------------------------------------------- search
def filter(name: str, string: str, **attrs: Any) -> Node:
    """A predefined search filter (``domain``, ``context``, ``help``)."""
    return Node("filter", {"name": name, "string": string, **attrs})


def group_by(field: str, string: str | None = None, **attrs: Any) -> Node:
    """A predefined grouping on a stored ``field`` (named ``group_by_<field>`` unless
    ``name`` is given; ``string`` defaults to the field's label in the client)."""
    attrs.setdefault("name", f"group_by_{field}")
    return Node("group_by", {"field": field, "string": string, **attrs})


# ---------------------------------------------------------------- inheritance (ARCHITECTURE §6.3)
POSITIONS = ("before", "after", "inside", "replace", "attributes")


def _target(node: Node) -> str:
    """The XPath of the node ``node`` stands for: same tag and ``name`` (``for`` for labels),
    outside subviews."""
    if not isinstance(node, Node):
        raise TypeError(f"a target is a ui node, not {node!r}")
    key = "for" if node.tag == "label" else "name"
    value = node.attrs.get(key)
    if node.children or set(node.attrs) - {key}:
        raise ValueError(f"target <{node.tag}>: give only its {key}, without children")
    if value is None:
        return f"//{node.tag}[not(ancestor::field)]"
    if not isinstance(value, str) or "'" in value:
        raise ValueError(f"target <{node.tag}>: {key} must be a string without quotes")
    return f"//{node.tag}[@{key}='{value}'][not(ancestor::field)]"


def xpath(expr: str, position: str = "inside", **attrs: Any) -> Node:
    """Change the one node the XPath ``expr`` selects; call the result with the nodes to put
    at ``position``: ``ui.xpath("//page[@name='lines']//list")(ui.field("discount"))``.

    With ``position="attributes"``, the keyword arguments are the attributes to set.
    """
    if position not in POSITIONS:
        raise ValueError(f"unknown position {position!r} (use {', '.join(POSITIONS)})")
    if not isinstance(expr, str) or not expr:
        raise ValueError("an xpath needs an expression")
    if attrs and position != "attributes":
        raise ValueError("only position='attributes' takes attributes")
    spec: dict[str, Any] = {"expr": expr, "position": position}
    if position == "attributes":
        if not attrs:
            raise ValueError("position='attributes' needs attributes to set")
        spec["set"] = _attrs("xpath", attrs)
    return Node("xpath", spec)


def before(target: Node, *nodes: Node) -> Node:
    """Insert ``nodes`` before ``target`` (a node with the target's tag and name)."""
    return xpath(_target(target), "before")(*nodes)


def after(target: Node, *nodes: Node) -> Node:
    """Insert ``nodes`` after ``target``."""
    return xpath(_target(target), "after")(*nodes)


def inside(target: Node, *nodes: Node) -> Node:
    """Append ``nodes`` to the children of ``target``."""
    return xpath(_target(target), "inside")(*nodes)


def move(target: Node) -> Node:
    """Stands for ``target`` itself among the nodes a change puts somewhere: it is taken from
    where it is, with what it holds: ``ui.after(ui.field("name"), ui.move(ui.field("ref")))``."""
    return Node("move", {"expr": _target(target)})


def replace(target: Node, *nodes: Node) -> Node:
    """Replace ``target`` with ``nodes`` (no nodes: remove it)."""
    return xpath(_target(target), "replace")(*nodes)


def attributes(target: Node, **attrs: Any) -> Node:
    """Set attributes of ``target``: ``ui.attributes(ui.field("name"), readonly=True)``."""
    return xpath(_target(target), "attributes", **attrs)


def inherit(*changes: Node) -> Node:
    """The architecture of an inheriting view: changes applied in order."""
    for change in changes:
        if not isinstance(change, Node) or change.tag != "xpath":
            raise TypeError(f"ui.inherit() takes ui.after/before/inside/replace/attributes/xpath "
                            f"changes, not {change!r}")  # fmt: skip
    return Node("inherit", {}, changes)
