# SPDX-License-Identifier: Apache-2.0
"""Checks of view architectures against their model (ARCHITECTURE §6.1).

:func:`validate` raises :class:`ViewError` for a view that uses an unknown tag, attribute or
field, nests nodes where they do not belong, names two nodes alike, or has a button calling a
method that is not public. The message names the view and the path to the faulty node.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from modora.orm.api import is_public_method
from modora.orm.client import _NOT_GROUPABLE, VIEW_TYPES
from modora.views.expressions import EXPRESSION_ATTRS, ExpressionError, parse, variables

if TYPE_CHECKING:
    from modora.orm.fields import Field
    from modora.orm.models import BaseModel
    from modora.ui import Node

__all__ = ["KnownViews", "ViewError", "validate"]

KnownViews = Mapping[str, "tuple[str, str, str] | None"]
"""The stored views by external id: ``(model, type, mode)``, or ``None`` for one that need not
exist (a field naming it shows the default view then)."""


class ViewError(ValueError):
    """A view architecture is invalid."""


# Tags each view type may contain (subviews of x2many fields are checked as views of their own).
_CONTENT = {
    "form": {"header", "sheet", "group", "notebook", "page", "field", "button", "separator",
             "label", "div", "chatter", "custom_fields", "stat_buttons", "stat_button"},
    "list": {"field", "button", "custom_fields"},
    "search": {"field", "filter", "group_by", "separator", "custom_fields"},
    "kanban": {"field", "button", "div", "separator"},
    "pivot": {"field"},
    "graph": {"field"},
    "calendar": {"field"},
    "activity": {"field"},
    "dashboard": {"kpi", "tile"},
}  # fmt: skip
_LEAVES = {"button", "separator", "label", "filter", "group_by", "chatter", "custom_fields",
           "stat_button", "kpi"}  # fmt: skip
_NAMED = {
    "kpi",
    "tile",
    "field",
    "group",
    "notebook",
    "page",
    "separator",
    "div",
    "filter",
    "group_by",
}

_ATTRS: dict[str, set[str]] = {
    "list": {"string", "editable", "default_order", "create", "delete", "limit", "class",
             "parent", "text_rows"},
    "form": {"string", "create", "edit", "delete", "class", "settings", "parent"},
    "search": {"string"},
    "kanban": {"string", "default_group_by", "default_order", "quick_create", "create", "limit",
               "progress", "sum", "class", "parent"},
    "pivot": {"string", "default_order", "limit"},
    "graph": {"string", "type", "stacked", "cumulative"},
    "calendar": {"string", "date_start", "date_stop", "all_day", "color", "mode", "create",
                 "edit", "delete", "quick_create", "limit"},
    "activity": {"string", "limit"},
    "dashboard": {"string"},
    "kpi": {"name", "string", "model", "domain", "measure", "aggregate", "date", "period",
            "good", "icon", "action"},
    "tile": {"name", "string", "model", "domain", "date", "last", "width", "action"},
    "button": {"name", "string", "type", "action", "class", "icon", "invisible", "context",
               "confirm", "help"},
    "stat_button": {"name", "string", "type", "action", "icon", "count", "counts", "invisible",
                    "context", "help"},
    "stat_buttons": {"invisible"},
    "header": {"invisible"},
    "chatter": {"invisible"},
    "custom_fields": set(),
    "sheet": {"class"},
    "group": {"name", "string", "col", "invisible", "class"},
    "notebook": {"name", "invisible", "class"},
    "page": {"name", "string", "invisible"},
    "separator": {"name", "string", "invisible"},
    "label": {"for", "string", "invisible", "class"},
    "div": {"name", "invisible", "class"},
    "filter": {"name", "string", "domain", "context", "help", "invisible"},
    "group_by": {"name", "field", "string", "invisible"},
}  # fmt: skip
_FIELD_ATTRS = {"name", "string", "widget", "options", "invisible", "readonly", "required",
                "domain", "context", "help", "placeholder"}  # fmt: skip
_FIELD_EXTRA = {
    "form": {"nolabel", "class", "views", "mode"},
    "list": {"sum", "avg", "optional", "column_invisible"},
    "search": {"operator", "filter_domain"},
    "kanban": {"class", "views", "mode"},
    "calendar": {"filter"},
    "activity": set(),
}
# the fields of pivot and graph views are groupings and measures, not shown values
_GROUPED_FIELD_ATTRS = {"name", "string", "role", "interval", "aggregate"}
_SEARCH_FIELD_ATTRS = {"name", "string", "operator", "filter_domain", "context", "invisible",
                       "help"}  # fmt: skip

_EXPRESSIONS = {"invisible", "readonly", "required", "column_invisible"}
_DOMAINS = {"domain", "filter_domain"}
_BOOLEANS = {"create", "delete", "edit", "quick_create", "nolabel", "settings", "stacked",
             "cumulative", "filter", "counts"}  # fmt: skip
_POSITIVE = {"limit", "col", "width"}
_CHOICES = {
    "editable": ("top", "bottom"),
    "optional": ("show", "hide"),
    "type": ("object", "action"),
    "interval": ("year", "quarter", "month", "week", "day"),
    "aggregate": ("sum", "avg", "min", "max"),
    "mode": ("month", "week", "day"),
    "period": ("day", "week", "month", "quarter", "year"),
    "good": ("up", "down"),
}
_LAST = re.compile(r"[1-9][0-9]{0,3} (day|week|month|quarter|year)s?")
_CHART_TYPES = ("bar", "line", "pie")
_ROLES = {"pivot": ("row", "column", "measure"), "graph": ("group", "measure")}
_NUMERIC = {"integer", "float", "monetary"}
_X2MANY = {"one2many", "many2many"}
SUBVIEWS = ("list", "form", "kanban")  # what shows the records of an x2many field
_SWITCHED = ("list", "kanban")  # those a user switches between (a form opens one record)
_VIEW_ID = re.compile(r"[a-z_][a-z0-9_]*\.[a-z_][a-z0-9_]*\Z")
_ACTION_REF = re.compile(r"action-[1-9][0-9]*\Z")  # one made in the client, by its id
_FILTERS = {"many2one", "many2many", "selection", "boolean"}  # calendars filter by these


def _label(node: Node) -> str:
    key = node.attrs.get("name") or node.attrs.get("for")
    return f"{node.tag}[{key}]" if isinstance(key, str) else node.tag


def _check_value(where: str, name: str, value: Any) -> None:
    if name in _EXPRESSIONS:
        ok, expected = isinstance(value, bool | str), "a boolean or an expression"
    elif name in _DOMAINS:
        ok, expected = isinstance(value, list | str), "a domain list or an expression"
    elif name == "context":
        ok, expected = isinstance(value, Mapping | str), "an object or an expression"
    elif name in ("options", "text_rows"):
        ok, expected = isinstance(value, Mapping), "an object"
    elif name in _BOOLEANS:
        ok, expected = isinstance(value, bool), "a boolean"
    elif name in _POSITIVE:
        ok = isinstance(value, int) and not isinstance(value, bool) and value > 0
        expected = "a positive integer"
    elif name in _CHOICES:
        ok, expected = value in _CHOICES[name], " or ".join(map(repr, _CHOICES[name]))
    else:
        ok, expected = isinstance(value, str) and bool(value), "a non-empty string"
    if not ok:
        raise ViewError(f"{where}: {name} must be {expected}, not {value!r}")


class _Validator:
    def __init__(self, view: str, views: KnownViews | None = None) -> None:
        self.view = view
        self.views = views
        self.parent_model: type[BaseModel] | None = None  # the record holding a subview

    def fail(self, path: str, message: str) -> ViewError:
        return ViewError(f"{self.view}: {path}: {message}")

    def field(self, model: type[BaseModel], name: Any, path: str) -> Field[Any]:
        field = model._fields.get(name) if isinstance(name, str) else None
        if field is None:
            raise self.fail(path, f"{model._name} has no field {name!r}")
        return field

    def domain(
        self, domain: list[Any] | tuple[Any, ...], model: type[BaseModel], path: str
    ) -> None:
        """The fields a domain given as a list names exist."""
        for term in domain:
            if not isinstance(term, list | tuple) or len(term) != 3 or not isinstance(term[0], str):
                continue
            holder: Any = model
            for name in term[0].split("."):
                if holder is None:
                    raise self.fail(path, f"{term[0]} goes through a field without records")
                field = self.field(holder, name, path)
                target = getattr(field, "comodel_name", None)
                holder = model.pool.models.get(target) if target else None  # type: ignore[attr-defined]
            if term[1] in ("any", "not any") and holder and isinstance(term[2], list | tuple):
                self.domain(term[2], holder, path)

    def check(self, arch: Node, model: type[BaseModel], view_type: str, path: str) -> None:
        if arch.tag != view_type:
            raise self.fail(path, f"a {view_type} view must start with <{view_type}>")
        self.attributes(arch, view_type, model, path)
        if (parent := arch.attrs.get("parent")) is not None:
            holder = self.parent_model or model.pool.models.get(parent)
            if holder is None or holder._name != parent:
                raise self.fail(path, f"parent: the lines are not of a record of {parent!r}")
            self.parent_model = holder  # a view of its own whose records are lines
        names: dict[tuple[str, str], str] = {}
        for child in arch.children:
            self.node(child, arch, model, view_type, f"{path} > {_label(child)}", names)

    def attributes(self, node: Node, view_type: str, model: type[BaseModel], path: str) -> None:
        if node.tag == "field":
            if view_type == "search":
                allowed = _SEARCH_FIELD_ATTRS
            elif view_type in _ROLES:
                allowed = _GROUPED_FIELD_ATTRS
            else:
                allowed = _FIELD_ATTRS | _FIELD_EXTRA[view_type]
        else:
            allowed = _ATTRS[node.tag]
        for name, value in node.attrs.items():
            if name not in allowed:
                raise self.fail(
                    path,
                    f"unknown attribute {name!r} on <{node.tag}> in a {view_type} view "
                    f"(use {', '.join(sorted(allowed))})",
                )
            if node.tag == "graph" and name == "type":
                if value not in _CHART_TYPES:
                    raise self.fail(path, f"type must be {' or '.join(map(repr, _CHART_TYPES))}")
                continue
            if node.tag == "kanban" and name == "sum" and isinstance(value, list):
                continue  # several totals: their fields are checked below
            if node.tag == "field" and name in ("views", "mode"):
                continue  # checked with the field's subviews
            _check_value(path, name, value)
            if isinstance(value, str) and name in EXPRESSION_ATTRS:
                self.expression(path, name, value, model, view_type)
        if node.tag == "kanban" and "default_group_by" in node.attrs:
            self.groupable(model, node.attrs["default_group_by"], path)
        if node.tag == "kanban" and "progress" in node.attrs:
            field = self.field(model, node.attrs["progress"], path)
            if field.type != "selection" or not field.saved:
                raise self.fail(path, "progress is a stored selection field")
        if node.tag == "kanban" and "sum" in node.attrs:
            totals = node.attrs["sum"]
            for name in totals if isinstance(totals, list) else [totals]:
                field = self.field(model, name, path)
                if field.type not in _NUMERIC or not field.saved:
                    raise self.fail(path, "sum is a stored number field, or a list of them")
        if node.tag == "calendar":
            self.calendar(node, model, path)
        if node.tag == "list" and "text_rows" in node.attrs:
            self.text_rows(node, model, path)
        if node.tag == "activity" and not hasattr(model, "activity_board"):
            raise self.fail(path, f"{model._name} has no activities (inherit mail.thread)")
        if node.tag == "pivot" and "default_order" in node.attrs:
            name, _, direction = node.attrs["default_order"].partition(" ")
            if name != "__count" and self.field(model, name, path).type not in _NUMERIC:
                raise self.fail(path, f"default_order: {name} is not a measure")
            if direction not in ("", "asc", "desc"):
                raise self.fail(path, "default_order is a measure, then asc or desc")
        if node.tag == "pivot" and "limit" in node.attrs:
            limit = node.attrs["limit"]
            if type(limit) is not int or limit < 1 or "default_order" not in node.attrs:
                raise self.fail(path, "limit is a number of rows, with a default_order")

    def text_rows(self, node: Node, model: type[BaseModel], path: str) -> None:
        """The rows of a list that hold a text instead of values."""
        given = node.attrs["text_rows"]
        if not {"by", "text"} <= given.keys() <= {"by", "text", "headings", "notes"}:
            raise self.fail(path, "text_rows has by, text, and headings or notes")
        shown = {child.attrs.get("name") for child in node.children if child.tag == "field"}
        for name in (given["by"], given["text"]):
            if name not in shown:
                raise self.fail(path, f"text_rows: the list has no field {name!r}")
        by, text = (self.field(model, given[key], path) for key in ("by", "text"))
        if by.type != "selection" or text.type not in ("char", "text"):
            raise self.fail(path, "text_rows: by is a selection, text a text field")
        known = getattr(by, "selection", None)
        for value in (*given.get("headings", ()), *given.get("notes", ())):
            if isinstance(known, list) and value not in dict(known):
                raise self.fail(path, f"text_rows: {given['by']} has no value {value!r}")

    def calendar(self, node: Node, model: type[BaseModel], path: str) -> None:
        """The fields a calendar places its records by."""
        if "date_start" not in node.attrs:
            raise self.fail(path, "a calendar needs date_start, a date or datetime field")
        start = self.field(model, node.attrs["date_start"], path)
        for name in ("date_start", "date_stop"):
            if name not in node.attrs:
                continue
            field = self.field(model, node.attrs[name], path)
            if field.type not in ("date", "datetime") or not field.saved:
                raise self.fail(path, f"{name} is a stored date or datetime field")
            if field.type != start.type:
                raise self.fail(path, "date_start and date_stop are of the same type")
        if "all_day" in node.attrs:
            field = self.field(model, node.attrs["all_day"], path)
            if field.type != "boolean" or start.type != "datetime":
                raise self.fail(path, "all_day is a boolean field, beside a datetime date_start")
        if "color" in node.attrs:
            field = self.field(model, node.attrs["color"], path)
            if field.type not in ("many2one", "selection", "integer", "boolean"):
                raise self.fail(path, "color is a many2one, selection, integer or boolean field")

    def expression(
        self, path: str, attr: str, source: str, model: type[BaseModel], view_type: str
    ) -> None:
        try:
            tree = parse(source)
        except ExpressionError as error:
            raise self.fail(path, f"{attr}: {error}") from None
        for name in variables(tree):
            if name.startswith("parent."):
                if self.parent_model is None:
                    raise self.fail(
                        path,
                        f"{attr}: parent.* is only known in "
                        "subviews, and in views that say of what: parent=<model>",
                    )
                self.field(self.parent_model, name[7:], path)
            elif name in ("uid", "today") or (name == "self" and view_type == "search"):
                continue
            elif view_type == "dashboard":
                raise self.fail(path, f"{attr}: a dashboard has no record field {name!r}")
            elif view_type == "search":
                raise self.fail(path, f"{attr}: a search view has no record field {name!r}")
            elif name not in model._fields:
                raise self.fail(path, f"{attr}: {model._name} has no field {name!r}")

    def groupable(self, model: type[BaseModel], name: Any, path: str) -> None:
        field = self.field(model, name, path)
        if not (field.column or field.keyed) or field.type in _NOT_GROUPABLE:
            raise self.fail(path, f"cannot group by {model._name}.{name} (not a stored column)")

    def node(
        self,
        node: Node,
        parent: Node,
        model: type[BaseModel],
        view_type: str,
        path: str,
        names: dict[tuple[str, str], str],
    ) -> None:
        tag = node.tag
        if tag not in _CONTENT[view_type]:
            raise self.fail(path, f"<{tag}> is not allowed in a {view_type} view")
        if tag == "custom_fields" and not getattr(model, "_custom_fields", False):
            raise self.fail(path, f"<custom_fields> needs _custom_fields = True on {model._name}")
        if tag == "chatter" and not hasattr(model, "message_fetch"):
            raise self.fail(path, f"<chatter> needs the mail.thread mixin on {model._name}")
        if tag in ("header", "sheet", "chatter"):
            if parent.tag != "form":
                raise self.fail(path, f"<{tag}> must be a direct child of <form>")
            if (tag, "") in names:
                raise self.fail(path, f"a form has one <{tag}>")
            names[(tag, "")] = path
        if tag == "stat_buttons":
            if parent.tag != "sheet":
                raise self.fail(path, "<stat_buttons> must be a direct child of <sheet>")
            if (tag, "") in names:
                raise self.fail(path, "a form has one <stat_buttons>")
            names[(tag, "")] = path
        if (tag == "stat_button") != (parent.tag == "stat_buttons"):
            raise self.fail(path, "<stat_buttons> holds <stat_button> nodes, and only those")
        if (tag == "page") != (parent.tag == "notebook"):
            raise self.fail(path, "<notebook> holds <page> nodes, and only those")
        if tag in ("kpi", "tile") and "model" in node.attrs:
            found = model.pool.models.get(node.attrs["model"])  # type: ignore[attr-defined]
            if found is None:
                raise self.fail(path, f"unknown model {node.attrs['model']!r}")
            model = found
        self.attributes(node, view_type, model, path)
        name = node.attrs.get("name")
        if tag in _NAMED and isinstance(name, str):
            key = (tag, name)
            if key in names:
                raise self.fail(path, f"<{tag} name={name!r}> is already used at {names[key]}")
            names[key] = path
        if tag in _LEAVES and node.children:
            raise self.fail(path, f"<{tag}> has no children")
        if tag == "field":
            self.field_node(node, model, view_type, path)
            return
        if tag in ("button", "stat_button"):
            self.button(node, model, path)
            if tag == "stat_button" and "count" in node.attrs:
                self.field(model, node.attrs["count"], path)
        elif tag == "label":
            self.field(model, node.attrs.get("for"), path)
        elif tag == "group_by":
            self.groupable(model, node.attrs.get("field"), path)
        elif tag in ("kpi", "tile"):
            self.tile(node, model, path)
            return
        elif tag == "filter" and isinstance(node.attrs.get("domain"), list | tuple):
            self.domain(node.attrs["domain"], model, path)
        if tag == "filter" and "string" not in node.attrs:
            raise self.fail(path, "a filter needs a string")
        for child in node.children:
            self.node(child, node, model, view_type, f"{path} > {_label(child)}", names)

    def tile(self, node: Node, model: type[BaseModel], path: str) -> None:
        """A number or a view of a dashboard, of the records of ``model``."""
        attrs = node.attrs
        if "date" in attrs:
            field = self.field(model, attrs["date"], path)
            if field.type not in ("date", "datetime") or not field.saved:
                raise self.fail(path, "date is a stored date or datetime field")
        if node.tag == "kpi":
            if "measure" in attrs:
                field = self.field(model, attrs["measure"], path)
                if field.type not in _NUMERIC or not field.column:
                    raise self.fail(path, "measure is a stored number field")
            elif "aggregate" in attrs:
                raise self.fail(path, "aggregate needs a measure")
            if "period" in attrs and "date" not in attrs:
                raise self.fail(path, "period needs a date field")
            return
        if ("last" in attrs) != ("date" in attrs):
            raise self.fail(path, "date and last go together (the records of the last months)")
        if "last" in attrs and not _LAST.fullmatch(attrs["last"]):
            raise self.fail(path, "last is a number of days, weeks, months, quarters or years")
        if attrs.get("width", 1) > 4:
            raise self.fail(path, "a tile is at most 4 columns wide")
        if len(node.children) != 1 or node.children[0].tag not in ("graph", "pivot", "list"):
            raise self.fail(path, "a tile holds one graph, pivot or list")
        view = node.children[0]
        self.check(view, model, view.tag, f"{path} > {view.tag}")

    def field_node(self, node: Node, model: type[BaseModel], view_type: str, path: str) -> None:
        field = self.field(model, node.attrs.get("name"), path)
        if view_type == "search" and not (field.saved or field.search):
            raise self.fail(path, f"{model._name}.{field.name} is not searchable")
        if view_type in _ROLES:
            self.grouped_field(node, model, view_type, path)
            return
        for total in ("sum", "avg"):
            if total in node.attrs and field.type not in _NUMERIC:
                raise self.fail(path, f"{total} needs a numeric field, not a {field.type} field")
        if node.attrs.get("filter") and field.type not in _FILTERS:
            raise self.fail(path, f"filter needs one of {', '.join(sorted(_FILTERS))}")
        if not (node.children or "views" in node.attrs or "mode" in node.attrs):
            return
        if field.type not in _X2MANY or view_type in ("list", "search", "calendar", "activity"):
            raise self.fail(
                path, "only One2many and Many2many fields of forms and kanban views hold subviews"
            )
        comodel = model.pool[field.comodel_name]  # type: ignore[attr-defined]
        self.subview_names(node, comodel, path)
        seen: set[str] = set()
        for sub in node.children:
            sub_path = f"{path} > {sub.tag}"
            if sub.tag not in SUBVIEWS:
                raise self.fail(sub_path, "the children of a field are list, form or kanban views")
            if sub.tag in seen:
                raise self.fail(sub_path, f"a second <{sub.tag}> subview")
            seen.add(sub.tag)
            outer, self.parent_model = self.parent_model, model
            try:
                self.check(sub, comodel, sub.tag, sub_path)
            finally:
                self.parent_model = outer

    def subview_names(self, node: Node, comodel: type[BaseModel], path: str) -> None:
        """``views`` (stored views by type) and ``mode`` (which show, in order) of a field."""
        if "mode" in node.attrs:
            mode = node.attrs["mode"]
            types = [part.strip() for part in mode.split(",")] if isinstance(mode, str) else []
            if not types or len(set(types)) != len(types) or not set(types) <= set(_SWITCHED):
                raise self.fail(path, f"mode is 'list', 'kanban' or both, not {mode!r}")
        named = node.attrs.get("views", {})
        if not isinstance(named, Mapping):
            raise self.fail(path, "views is an object: {'list': 'module.view', 'form': …}")
        for type_, name in named.items():
            if type_ not in SUBVIEWS:
                raise self.fail(path, f"views: {type_!r} is not one of {', '.join(SUBVIEWS)}")
            if not isinstance(name, str) or not _VIEW_ID.match(name):
                raise self.fail(path, f"views: {name!r} is not an external id (module.name)")
            if self.views is None:
                continue
            if name not in self.views:
                raise self.fail(path, f"views: there is no view {name}")
            found = self.views[name]
            if found is None:
                continue
            if found[2] != "primary":
                raise self.fail(path, f"views: {name} is an extension of another view")
            if found[:2] != (comodel._name, type_):
                raise self.fail(
                    path,
                    f"views: {name} is a {found[1]} view of {found[0]}, "
                    f"not a {type_} view of {comodel._name}",
                )

    def grouped_field(self, node: Node, model: type[BaseModel], view_type: str, path: str) -> None:
        """A field of a pivot or graph view: a grouping (``role`` ``row``, ``column`` or
        ``group``, dates with an ``interval``) or a ``measure`` (with its ``aggregate``)."""
        roles = _ROLES[view_type]
        role = node.attrs.get("role", roles[0])
        if role not in roles:
            raise self.fail(path, f"role must be {' or '.join(map(repr, roles))}, not {role!r}")
        if node.children:
            raise self.fail(path, f"a field of a {view_type} view has no children")
        field = self.field(model, node.attrs.get("name"), path)
        if role == "measure":
            if field.type not in _NUMERIC or not (field.column or field.keyed):
                raise self.fail(path, f"a measure is a stored numeric field, not {field.name}")
            if "interval" in node.attrs:
                raise self.fail(path, "a measure has no interval")
            return
        self.groupable(model, field.name, path)
        if "aggregate" in node.attrs:
            raise self.fail(path, "only a measure has an aggregate")
        if "interval" in node.attrs and field.type not in ("date", "datetime"):
            raise self.fail(path, f"interval needs a date field, not a {field.type} field")

    def button(self, node: Node, model: type[BaseModel], path: str) -> None:
        name = node.attrs.get("name")
        action = node.attrs.get("action")
        if node.attrs.get("type", "object") == "action":
            ref = name if action is None else action
            if not isinstance(ref, str) or not ("." in ref or _ACTION_REF.match(ref)):
                raise self.fail(path, "an action button names an external id (module.name)")
            if action is not None and not isinstance(name, str):
                raise self.fail(path, "a button with an action needs a name of its own")
        elif action is not None or "counts" in node.attrs:
            raise self.fail(path, 'action and counts need type="action"')
        elif not isinstance(name, str) or not is_public_method(model, name):
            raise self.fail(path, f"{model._name} has no public method {name!r}")


def validate(
    arch: Node,
    model: type[BaseModel],
    view_type: str | None = None,
    *,
    view: str = "",
    views: KnownViews | None = None,
) -> None:
    """Check ``arch`` as a view of the registry class ``model``; raise :class:`ViewError`.

    ``view_type`` defaults to the root tag; ``view`` names the view in error messages. The
    views that fields name (``views={"form": …}``) are looked up in ``views``, when given.
    """
    view_type = view_type or arch.tag
    if view_type not in VIEW_TYPES:
        raise ViewError(
            f"{view or model._name}: unknown view type {view_type!r} (use {', '.join(VIEW_TYPES)})"
        )
    validator = _Validator(view or f"{model._name} {view_type} view", views)
    validator.check(arch, model, view_type, view_type)
