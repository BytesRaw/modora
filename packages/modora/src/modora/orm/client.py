# SPDX-License-Identifier: Apache-2.0
"""Model methods the web client calls over RPC (every model has them).

* :meth:`~ClientMethods.fields_get`: field descriptions;
* :meth:`~ClientMethods.get_views`: view architectures with the fields they use (generated
  defaults until stored views arrive, PLAN P6.3) and the user's rights on their models;
* :meth:`~ClientMethods.record_access`: the user's rights on given records, where record
  rules decide;
* :meth:`~ClientMethods.record_details`: who made and changed a record, and its external ids;
* :meth:`~ClientMethods.read_spec` / :meth:`~ClientMethods.search_read_spec`: reads driven by
  a *specification* that says which related records to read with which fields, in one batch
  per relation::

      orders.read_spec({
          "name": {},
          "customer_id": {"fields": {"display_name": {}}},
          "line_ids": {"fields": {"product": {}, "subtotal": {}}, "limit": 40},
      })
      # [{"id": 7, "name": "SO7", "customer_id": {"id": 3, "display_name": "Alice"},
      #   "line_ids": [{"id": 12, "product": "Pen", "subtotal": 7.5}, …]}]

  Lines may be many: with ``"rest": true`` those after the ``limit`` come as their ids, to be
  read when they are looked at, and ``"totals": ["subtotal:sum"]`` (``sum``, ``avg``, ``min``,
  ``max``) counts every line of a record; they are in ``"__totals"``, by field.

  A relational field without ``"fields"`` reads as in ``read()`` (an id, a list of ids); a
  binary field with ``{"size": true}`` reads as the size of its content in bytes (``None``
  when empty), without loading the content;
* :meth:`~ClientMethods.save`: create or write a form's values and read them back;
* :meth:`~ClientMethods.name_search`: ``[id, display_name]`` pairs for autocompletion, and
  :meth:`~ClientMethods.name_create` to create a record from a typed name;
* :meth:`~ClientMethods.read_group_spec`: groups with labels and the domain of each group.

``onchange`` and ``read_group`` themselves are regular ORM methods.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any, ClassVar

import sqlalchemy as sa

from modora.db.functions import in_ids
from modora.exceptions import AccessError, ConflictError, UserError
from modora.orm import api, custom_fields
from modora.orm.domains import And, Matches, Query, parse
from modora.orm.search_index import MIN_WORD
from modora.tools import json
from modora.tools.i18n import _

if TYPE_CHECKING:
    from modora.orm.environment import Environment
    from modora.orm.fields import Field

__all__ = ["VIEW_TYPES", "ClientMethods"]

VIEW_TYPES = ("list", "form", "search", "kanban", "pivot", "graph", "calendar", "activity",
              "dashboard")  # fmt: skip
#: Views of groups, not of records: their default architecture groups by one field.
_GROUPED_VIEWS = frozenset({"pivot", "graph"})
_MAGIC = ("create_uid", "create_date", "write_uid", "write_date")
_FIELD_ATTRIBUTES = (
    "type", "string", "help", "required", "readonly", "store", "searchable", "sortable",
    "groupable", "on_change",
    "relation", "relation_field", "selection", "digits", "size", "related", "groups",
)  # fmt: skip
_X2MANY = frozenset({"one2many", "many2many"})
_NUMBERS = frozenset({"integer", "float", "monetary"})
#: What totals of lines may be, over their values (None left out).
_TOTALS: dict[str, Callable[[list[Any]], Any]] = {
    "sum": sum,
    "avg": lambda values: sum(values) / len(values) if values else None,
    "min": lambda values: min(values, default=None),
    "max": lambda values: max(values, default=None),
}
_NOT_GROUPABLE = frozenset({"text", "html", "binary", "json", "one2many", "many2many"})


def shows_lines(type_: str, attrs: Mapping[str, Any], given: bool) -> bool:
    """Whether a field node shows its records as lines (with views of their own), not as tags
    or by a widget of an addon. ``given``: it has views, in place or by name."""
    widget = attrs.get("widget")
    if widget is None:
        return type_ == "one2many" or given or "mode" in attrs
    return widget in ("one2many", "many2many_list")


def placed_fields(arch: Mapping[str, Any]) -> set[tuple[str, str]]:
    """What a view (not its subviews) names: ``("field", name)`` and ``("group_by", field)``."""
    found: set[tuple[str, str]] = set()
    pending = list(arch["children"])
    while pending:
        node = pending.pop()
        tag, attrs = node["tag"], node["attrs"]
        if tag == "field":
            found.add((tag, str(attrs.get("name"))))
        elif tag == "group_by":
            found.add((tag, str(attrs.get("field") or attrs.get("name"))))
            pending.extend(node["children"])
        else:
            pending.extend(node["children"])
    return found


def custom_field_nodes(
    model: type[Any], parent: str, placed: set[tuple[str, str]]
) -> list[dict[str, Any]]:  # fmt: skip
    """The nodes standing for ``ui.custom_fields()`` in a ``parent`` node: list columns, search
    fields and group-bys, or form fields, but for those the view shows somewhere itself."""
    nodes: list[dict[str, Any]] = []
    for name, field in model._fields.items():
        if not field.custom:
            continue
        shown = ("field", name) in placed
        attrs: dict[str, Any] = {"name": name}
        if parent == "list":
            wide = field.type in ("text", "html", "one2many")
            attrs["optional"] = "hide" if wide else "show"
            if field.type == "monetary" and field.keyed:
                attrs["sum"] = field.string
        elif parent == "search":
            shown = shown or not (field.keyed or field.search) or field.type not in _SEARCHED
        if not shown:
            nodes.append({"tag": "field", "attrs": attrs, "children": []})
        groupable = (
            field.keyed and field.type not in _NOT_GROUPABLE and ("group_by", name) not in placed
        )
        if parent == "search" and groupable:
            nodes.append({"tag": "group_by", "attrs": {"name": f"group_by_{name}", "field": name},
                          "children": []})  # fmt: skip
    return nodes


_SEARCHED = frozenset({"char", "text", "selection", "many2one", "many2many"})
_LIST_SKIP = frozenset({"text", "html", "binary", "json", "one2many", "many2many"})
_LIST_MAX = 7


WRITTEN = ("write_date", "write_uid")
VERSION = "__version"
"""Name in a read specification that asks for the version of the records (:meth:`save`)."""
TOTALS = "__totals"
"""Name of the totals of a record's lines among the values it was read with."""


def _spec_names(model: Any, spec: Mapping[str, Any]) -> list[str]:
    if not isinstance(spec, Mapping):
        raise ValueError("a read specification is an object of field names")
    for name, sub in spec.items():
        if name not in model._fields:
            raise ValueError(f"invalid field {model._name}.{name}")
        if sub is not None and not isinstance(sub, Mapping):
            raise ValueError(f"the specification of {model._name}.{name} must be an object")
    return list(spec)


def _binary_sizes(records: Any, field: Any) -> dict[int, int]:
    """Sizes in bytes of a binary field's content per record id (empty ones left out), read
    without the content: from the attachments, or as the column's length in SQL."""
    ids = [i for i in records._ids if type(i) is int]
    if not ids:
        return {}
    if field.attachment:
        attachments = records.env(su=True)["sys.attachment"].search_read(
            [("res_model", "=", field.model_name), ("res_field", "=", field.name),
             ("res_id", "in", ids)],
            ["res_id", "size"],
        )  # fmt: skip
        return {row["res_id"]: row["size"] or 0 for row in attachments}
    if not field.column:  # computed: the value itself
        return {
            record.id: len(value)
            for record in records.browse(ids)
            if (value := field.__get__(record))
        }
    records.flush_model([field.name])
    table = records._sa_table
    column = table.c[field.name]
    sizes: dict[int, int] = {}
    for chunk in itertools.batched(ids, 10_000, strict=False):
        query = sa.select(table.c.id, sa.func.length(column)).where(
            in_ids(table.c.id, chunk), column.is_not(None)
        )
        sizes.update(records.env.cr.execute(query).fetchall())
    return sizes


def _group_conditions(spec: str, value: Any) -> list[Any]:
    """What selects the records of a group: ``value`` is the one of ``spec`` (``date:month``)."""
    name, _, granularity = spec.partition(":")
    if isinstance(value, dict):
        value = value["id"]
    if granularity and value is not None:
        return [(name, ">=", value), (name, "<", _period_end(value, granularity))]
    return [(name, "=", value if value is not None else False)]


def _period_end(start: date, granularity: str) -> date:
    if granularity == "day":
        return start + timedelta(days=1)
    if granularity == "week":
        return start + timedelta(days=7)
    months = {"month": 1, "quarter": 3, "year": 12}[granularity]
    month = start.month - 1 + months
    return date(start.year + month // 12, month % 12 + 1, 1)


def _action_of(node: Mapping[str, Any]) -> str | None:
    """The action a button names (an external id, or ``action-<id>``), if it does."""
    attrs = node["attrs"]
    if node["tag"] not in ("button", "stat_button") or attrs.get("type") != "action":
        return None
    return attrs.get("action") or attrs.get("name")


class ClientMethods:
    """Mixed into every model (``BaseModel``)."""

    __slots__ = ()

    if TYPE_CHECKING:
        _fields: ClassVar[dict[str, Field[Any]]]
        _name: ClassVar[str]
        _description: ClassVar[str | None]
        _rec_name: ClassVar[str | None]
        env: Environment

        def __getattr__(self, name: str) -> Any: ...

    # ------------------------------------------------------------ fields
    @api.readonly
    def fields_get(
        self, fields: Sequence[str] | None = None, attributes: Sequence[str] | None = None
    ) -> dict[str, dict[str, Any]]:
        """Descriptions of the readable fields (or of ``fields``), limited to ``attributes``."""
        wanted = set(attributes) if attributes else None
        readable = set(self._readable_fields())
        registry = self.env.registry
        onchanges = registry.onchange_methods.get(self._name, {})
        from modora.tools.i18n import registry_catalog

        terms = registry_catalog(registry, self.env.lang)
        result: dict[str, dict[str, Any]] = {}
        for name in fields or self._fields:
            field = self._fields.get(name)
            if field is None:
                raise ValueError(f"invalid field {self._name}.{name}")
            if name not in readable:
                continue
            description: dict[str, Any] = {
                "type": field.type,
                "string": terms.get(field.string, field.string),
                "help": terms.get(field.help, field.help) if field.help else field.help,
                "required": bool(field.required),
                "readonly": bool(field.readonly),
                "store": field.saved,
                # usable in a domain (the client's custom filters offer these)
                "searchable": bool(field.saved or field.search),
                "sortable": (bool(field.column or field.keyed) and field.type != "many2many")
                or name == "id",
                "groupable": bool(field.column or field.keyed) and field.type not in _NOT_GROUPABLE,
                # changing it in a form may change other fields (computes, @onchange methods)
                "on_change": name in onchanges or field in registry.field_triggers,
            }
            if field.relational:
                description["relation"] = field.comodel_name
                if field.type == "one2many":
                    description["relation_field"] = field.inverse_name
            if field.type == "selection":
                description["selection"] = [
                    [key, terms.get(str(label), str(label))]
                    for key, label in field.get_values(self)  # type: ignore[attr-defined]
                ]
            if getattr(field, "digits", None):
                description["digits"] = list(field.digits)  # type: ignore[attr-defined]
            if getattr(field, "size", None):
                description["size"] = field.size  # type: ignore[attr-defined]
            if field.related:
                description["related"] = field.related
            if field.translate:
                description["translate"] = True
            if field.per_company:
                description["per_company"] = True
            if field.custom:
                description["custom"] = True
                if field.formula is not None:
                    description["formula"] = field.formula.source
            if field.widget:
                description["widget"] = field.widget
            if getattr(field, "same_company", False):
                description["same_company"] = True
            if wanted is not None:
                description = {k: v for k, v in description.items() if k in wanted}
            result[name] = description
        return result

    # ------------------------------------------------------------ views
    def _default_view_fields(self, view_type: str) -> list[str]:
        readable = [n for n in self._readable_fields() if n not in _MAGIC and n != "id"]
        rec_name = self._rec_name if self._rec_name in readable else None
        if view_type == "form":
            return [n for n in readable if n != "display_name"]
        if view_type == "list":
            names = [rec_name] if rec_name else ["display_name"]
            for name in readable:
                field = self._fields[name]
                if len(names) >= _LIST_MAX:
                    break
                if name in names or name == "active" or not field.saved:
                    continue
                if field.type not in _LIST_SKIP:
                    names.append(name)
            return names
        if view_type in _GROUPED_VIEWS:
            grouped = [
                n for n in readable
                if self._fields[n].store and self._fields[n].column
                and self._fields[n].type in ("selection", "many2one")
            ]  # fmt: skip
            return sorted(grouped, key=lambda n: self._fields[n].type != "selection")[:1]
        return [rec_name] if rec_name else []

    @api.readonly
    def get_views(
        self, views: Sequence[Sequence[Any]], options: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        """Architectures for ``views`` (``[[view_id, view_type], …]``; ``view_id`` is a
        ``sys.view`` id, an external id or ``None`` for the model's first primary view of the
        type), the fields of the models they show and what the user may do with their
        records (``access``, see :meth:`_client_access`). An architecture is a JSON tree of
        ``{"tag", "attrs", "children"}`` nodes with compiled expressions (ARCHITECTURE §6.5),
        without the fields the user may not read.

        The views that show the records of One2many and Many2many fields come along: those
        written in place are the field's children; the others, named by the field (``views``) or
        the default ones of the model, are in ``subviews``, each once, under the keys that the
        field's ``views`` give by type (ARCHITECTURE §6.3).

        A model without a stored view of a type gets one generated from its fields.
        """
        registry = self.env.registry
        stored = self.env["sys.view"] if "sys.view" in registry else None
        models: dict[str, Any] = {self._name: self._client_model()}
        result: dict[str, Any] = {}
        wanted: dict[str, tuple[str, str, str | None]] = {}
        for item in views:
            if not isinstance(item, list | tuple) or len(item) != 2:
                raise ValueError("views are [view_id, view_type] pairs")
            view_id, view_type = item
            if view_type not in VIEW_TYPES:
                raise ValueError(f"unknown view type {view_type!r} (use {', '.join(VIEW_TYPES)})")
            if view_type == "activity" and not hasattr(self, "activity_board"):
                raise ValueError(f"{self._name} has no activities (it needs mail.thread)")
            if view_id is not None and not isinstance(view_id, int | str):
                raise ValueError("a view id is an integer, an external id or null")
            found = (
                stored._client_view(self._name, view_type, view_id) if stored is not None else None
            )
            if found is None:
                result[view_type] = {
                    "id": None,
                    "model": self._name,
                    "arch": self._default_arch(view_type),
                }
            else:
                arch = self._client_arch(found["arch"], models, wanted)
                result[view_type] = {"id": found["id"], "model": self._name, "arch": arch}
        if "list" in result:
            models[self._name]["batch_actions"] = self._client_batch_actions()
        if "list" in result or "form" in result:
            models[self._name]["record_actions"] = self._client_record_actions()
        # a view of the model itself that was asked for is not repeated
        own = [f"{self._name}/{type_}" for view_id, type_ in views if view_id is None]
        subviews = self._client_subviews(wanted, models, own) if stored is not None else {}
        self._client_buttons([view["arch"] for view in (*result.values(), *subviews.values())])
        return {"views": result, "subviews": subviews, "models": models}

    def _client_subviews(
        self,
        wanted: dict[str, tuple[str, str, str | None]],
        models: dict[str, Any],
        known: Sequence[str],
    ) -> dict[str, Any]:
        """The views of ``wanted`` (key → model, type, external id) and those that their own
        fields need, each once however often it is used, but for the ``known`` ones. A form that
        no module defines is left out: the client makes one from the list's columns."""
        result: dict[str, Any] = dict.fromkeys(known)
        while pending := {key: ask for key, ask in wanted.items() if key not in result}:
            found = self.env["sys.view"]._client_views(pending.values())
            for key, ask in pending.items():
                records, view = self.env[ask[0]], found[ask]
                if view is not None:
                    arch = records._client_arch(view["arch"], models, wanted)
                    result[key] = {"id": view["id"], "model": ask[0], "arch": arch}
                elif ask[1] == "form":
                    result[key] = None
                else:
                    arch = records._client_arch(records._default_arch(ask[1]), models, wanted)
                    result[key] = {"id": None, "model": ask[0], "arch": arch}
        return {key: view for key, view in result.items() if view is not None}

    def _client_buttons(self, archs: Iterable[dict[str, Any]]) -> None:
        """Take the buttons out of ``archs`` whose action the user is not offered, and tell of
        the others what their action is (``action_type``, ``action_id``) and asks first."""
        holders: list[tuple[dict[str, Any], set[str]]] = []

        def walk(node: dict[str, Any]) -> None:
            refs = {ref for child in node["children"] if (ref := _action_of(child))}
            if refs:
                holders.append((node, refs))
            for child in node["children"]:
                walk(child)

        for arch in archs:
            walk(arch)
        if not holders or "sys.action" not in self.env.registry:
            return
        found = self.env["sys.action"]._offered_refs(set().union(*(refs for _n, refs in holders)))
        for node, _refs in holders:
            children = []
            for child in node["children"]:
                if ref := _action_of(child):
                    if ref not in found:
                        continue
                    action = found[ref]
                    asks = {"confirm": action["confirm"]} if action["confirm"] else {}
                    known = {"action_type": action["type"], "action_id": action["id"]}
                    child = {**child, "attrs": {**asks, **child["attrs"], **known}}
                children.append(child)
            node["children"] = children

    def _field_views(
        self, node: Mapping[str, Any], wanted: dict[str, tuple[str, str, str | None]], root: str
    ) -> dict[str, Any]:
        """A field node whose ``views`` hold, by type, the keys in ``wanted`` of the views it
        needs beside those written in place: the ones it names, and in forms, when it shows its
        records as lines, the default ones of the types in ``mode`` and the form of a line."""
        attrs = node["attrs"]
        field: Any = self._fields[attrs["name"]]
        named: Mapping[str, str] = attrs.get("views") or {}
        given = {child["tag"] for child in node["children"]}
        needed = dict.fromkeys(named)
        if root == "form" and shows_lines(field.type, attrs, bool(given or named)):
            shown = [part.strip() for part in attrs.get("mode", "list").split(",")]
            needed.update(dict.fromkeys([*shown, "form"]))
        keys = {}
        for type_ in needed:
            if type_ not in given:
                name = named.get(type_)
                keys[type_] = key = name or f"{field.comodel_name}/{type_}"
                wanted[key] = (field.comodel_name, type_, name)
        rest = {name: value for name, value in attrs.items() if name != "views"}
        return {**node, "attrs": {**rest, "views": keys} if keys else rest}

    def _client_batch_actions(self) -> list[dict[str, Any]]:
        """The methods marked with ``@api.batch_action`` that lists offer the user."""
        user = self.env.user
        from modora.tools.i18n import registry_catalog

        terms: Any = registry_catalog(self.pool, self.env.context.get("lang"))
        return [
            {
                "name": name,
                "string": terms.get(options["string"], options["string"]),
                "icon": options["icon"],
                "confirm": terms.get(options["confirm"], options["confirm"]),
            }
            for name, options in api.batch_actions(type(self)).items()
            if self._access_info(options["access"])[0]
            and (
                not options["groups"]
                or self.env.su
                or any(user.has_group(group.strip()) for group in options["groups"].split(","))
            )
        ]

    def _client_record_actions(self) -> list[dict[str, Any]]:
        """The actions on records made in Settings (``sys.action`` of the type ``server``)
        that lists and forms offer the user; ``conditional`` ones are for some records only
        (``sys.action.matching_actions`` tells for one)."""
        if "sys.action" not in self.env.registry:
            return []
        return [
            {"id": action.id, "name": action.name, "confirm": action.confirm or None,
             "in_list": action.in_list, "in_form": action.in_form,
             "conditional": bool(action.condition)}
            for action in self.env["sys.action"]._for_records(self._name)
            if action.in_list or action.in_form
        ]  # fmt: skip

    def _client_model(self) -> dict[str, Any]:
        # the field a name typed for a new record goes to (quick create), when there is one
        fields = self.fields_get()
        name = fields.get(self._rec_name or "", {})
        named = name.get("type") == "char" and name["store"] and not name["readonly"]
        return {
            "fields": fields,
            "access": self._client_access(),
            "rec_name": self._rec_name if named else None,
        }

    def _client_access(self) -> dict[str, Any]:
        """Whether the user may ``create``, ``write`` and ``unlink`` records of the model:
        true, false, or ``"some"`` when a record rule narrower than the one for reading
        decides for each record (:meth:`record_access` tells)."""
        readable = self._access_info("read")[1]
        access: dict[str, Any] = {"create": self._access_info("create")[0]}
        for operation in ("write", "unlink"):
            allowed, rule = self._access_info(operation)
            whole = not allowed or rule is None or rule == readable
            access[operation] = allowed if whole else "some"
        return access

    @api.readonly
    def record_access(self) -> dict[str, bool]:
        """Whether the user may ``write`` and ``unlink`` these records (all of them), record
        rules included."""
        result = {}
        for operation in ("write", "unlink"):
            try:
                self.check_access(operation)
            except AccessError:
                result[operation] = False
            else:
                result[operation] = True
        return result

    @api.readonly
    def record_details(self) -> dict[str, Any]:
        """Who made a record and when, who changed it last, and its external ids, for
        *Record details* in a form's menu."""
        self.ensure_one()
        self.check_access("read")
        record: Any = self.sudo()
        ids = []
        if "sys.external_id" in self.env.registry:
            rows = self.env["sys.external_id"].sudo().search_read(
                [("model", "=", self._name), ("res_id", "=", record.id)], ["module", "name"]
            )  # fmt: skip
            ids = [f"{row['module']}.{row['name']}" for row in rows]
        logged = record._log_access
        return {
            "id": record.id,
            "model": self._name,
            "external_ids": ids,
            "create_uid": (record.create_uid.display_name or None) if logged else None,
            "create_date": record.create_date if logged else None,
            "write_uid": (record.write_uid.display_name or None) if logged else None,
            "write_date": record.write_date if logged else None,
        }

    def _default_arch(self, view_type: str) -> dict[str, Any]:
        if view_type == "dashboard":
            count = {"name": "records", "string": self._description or self._name}
            return {"tag": "dashboard", "attrs": {},
                    "children": [{"tag": "kpi", "attrs": count, "children": []}]}  # fmt: skip
        children = [
            {"tag": "field", "attrs": {"name": name}, "children": []}
            for name in (self._default_view_fields(view_type) if view_type != "activity" else ())
        ]
        attrs: dict[str, Any] = {"string": self._description or self._name}
        if view_type == "calendar":
            attrs["date_start"] = self._default_calendar_field()
        return {"tag": view_type, "attrs": attrs, "children": children}

    def _default_calendar_field(self) -> str:
        """The first stored date of the model, else the day its records were created."""
        for name, field in self._fields.items():
            if field.type in ("date", "datetime") and field.saved and name not in _MAGIC:
                return name
        return "create_date"

    def _client_arch(
        self,
        arch: Mapping[str, Any],
        models: dict[str, Any],
        wanted: dict[str, tuple[str, str, str | None]],
        whole: tuple[str, set[tuple[str, str]]] | None = None,
    ) -> dict[str, Any]:
        """A copy of ``arch`` without the fields the user may not read (labels included);
        adds the fields of the models it shows to ``models``, and to ``wanted`` the views its
        fields need (:meth:`_field_views`). ``whole``: the type of the whole view and what it
        names (:func:`placed_fields`), given to the calls for its parts."""
        if self._name not in models:
            models[self._name] = self._client_model()
        readable = set(models[self._name]["fields"])
        whole = whole or (arch["tag"], placed_fields(arch))
        root, placed = whole
        children = []
        for child in arch["children"]:
            attrs = child["attrs"]
            if child["tag"] in ("kpi", "tile"):
                children.extend(self._client_tile(child, models, wanted))
                continue
            if child["tag"] == "custom_fields":
                nodes = custom_field_nodes(type(self), arch["tag"], placed)
                children.extend(
                    node for node in nodes
                    if node["attrs"].get("field", node["attrs"]["name"]) in readable
                )  # fmt: skip
                continue
            if child["tag"] == "field" and attrs.get("name") not in readable:
                continue
            if child["tag"] == "label" and attrs.get("for") not in readable:
                continue
            if child["tag"] == "stat_button" and attrs.get("count", "id") not in readable:
                continue
            if child["tag"] == "field" and self._fields[attrs["name"]].type in _X2MANY:
                child = self._field_views(child, wanted, root)
                comodel = self.env[self._fields[attrs["name"]].comodel_name]  # type: ignore[attr-defined]
                subviews = [comodel._client_arch(sub, models, wanted) for sub in child["children"]]
                children.append({**child, "children": subviews})
            else:
                part = self._client_arch(child, models, wanted, whole)
                if child["tag"] == "page" and child["children"] and not part["children"]:
                    continue  # a tab with nothing the user may read
                children.append(part)
        return {**arch, "children": children}

    def _client_tile(
        self,
        tile: Mapping[str, Any],
        models: dict[str, Any],
        wanted: dict[str, tuple[str, str, str | None]],
    ) -> list[dict[str, Any]]:
        """A number or view of a dashboard, if the user may read what it shows; its model
        is added to ``models``."""
        attrs = tile["attrs"]
        target = self.env[attrs.get("model") or self._name]
        if not target._access_info("read")[0]:
            return []
        if target._name not in models:
            models[target._name] = target._client_model()
        readable = models[target._name]["fields"]
        if any(attrs[name] not in readable for name in ("measure", "date") if name in attrs):
            return []
        views = [target._client_arch(view, models, wanted) for view in tile["children"]]
        return [{**tile, "children": views}]

    # ------------------------------------------------------------ specification reads
    @api.readonly
    def read_spec(self, spec: Mapping[str, Any]) -> list[dict[str, Any]]:
        """The records' values for a read specification (see the module docstring). The name
        ``__version`` asks for the version of each record, for :meth:`save`."""
        versioned = isinstance(spec, Mapping) and VERSION in spec
        if versioned:
            spec = {name: sub for name, sub in spec.items() if name != VERSION}
        names = _spec_names(self, spec)
        sizes = [
            n for n in names if self._fields[n].type == "binary" and (spec[n] or {}).get("size")
        ]
        # the version comes with the columns, in the same query
        extra = [n for n in WRITTEN if versioned and self._log_access and n not in names]
        rows = self.read([n for n in names if n != "id" and n not in sizes] + extra or ["id"])
        if sizes:
            self._check_field_access(sizes, "read")
            for name in sizes:
                by_id = _binary_sizes(self, self._fields[name])
                for row in rows:
                    row[name] = by_id.get(row["id"])
        self._load_names(spec, names, rows)
        for name in names:
            sub = spec[name] or {}
            field = self._fields[name]
            if not field.relational or "fields" not in sub:
                continue
            comodel = self.env[field.comodel_name]
            if field.type == "many2one":
                ids = list(dict.fromkeys(row[name] for row in rows if row[name]))
                by_id = {r["id"]: r for r in comodel.browse(ids).read_spec(sub["fields"])}
                for row in rows:
                    row[name] = by_id.get(row[name]) if row[name] else None
                continue
            if sub.get("totals"):
                every = [i for row in rows for i in row[name]]
                for row in rows:
                    lines = comodel.browse(row[name]).with_prefetch(every)
                    row.setdefault(TOTALS, {})[name] = lines._line_totals(sub["totals"])
            limit = sub.get("limit")
            if limit is not None and (not isinstance(limit, int) or limit < 0):
                raise ValueError(f"invalid limit for {self._name}.{name}")
            lists = [row[name] for row in rows]
            if sub.get("order"):
                every = list(dict.fromkeys(i for ids in lists for i in ids))
                ranked = comodel.search([("id", "in", every)], order=sub["order"]).ids
                rank = {id_: index for index, id_ in enumerate(ranked)}
                lists = [sorted(ids, key=lambda i: rank.get(i, len(rank))) for ids in lists]
            rest = [ids[limit:] if sub.get("rest") and limit is not None else [] for ids in lists]
            if limit is not None:
                lists = [ids[:limit] for ids in lists]
            every = list(dict.fromkeys(i for ids in lists for i in ids))
            by_id = {r["id"]: r for r in comodel.browse(every).read_spec(sub["fields"])}
            for row, ids, unread in zip(rows, lists, rest, strict=True):
                row[name] = [*(by_id[i] for i in ids if i in by_id), *unread]
        if versioned:
            versions = self._versions()
            for row in rows:
                for name in extra:
                    del row[name]
                row[VERSION] = versions.get(row["id"])
        return rows

    @api.private
    def _line_totals(self, totals: Sequence[str]) -> dict[str, float | None]:
        """``{"subtotal:sum": 120.5}``: aggregates of these records, unsaved values included.
        The lines of a record come with their columns in one query, so this rarely needs one."""
        lines: Any = self
        lines.check_access("read")
        result: dict[str, float | None] = {}
        for total in totals:
            name, _, function = str(total).partition(":")
            field = lines._fields.get(name)
            if field is None or field.type not in _NUMBERS or function not in _TOTALS:
                raise ValueError(f"invalid total {lines._name}.{total}")
            lines._check_field_access([name], "read")
            value = _TOTALS[function]([v for v in lines.mapped(name) if v is not None])
            result[total] = round(value, 9) if value else value  # no noise of adding up floats
        return result

    @api.private
    def _load_names(
        self, spec: Mapping[str, Any], names: Sequence[str], rows: Sequence[Mapping[str, Any]]
    ) -> None:
        """Load the names of the records that the Many2one fields of ``spec`` link to with one
        query for all their models, instead of one each. Only names that are one text column;
        those of other models are read as usual."""
        wanted: dict[str, set[int]] = {}
        for name in names:
            field, shown = self._fields[name], (spec[name] or {}).get("fields") or {}
            if field.type != "many2one" or "display_name" not in shown:
                continue
            if set(shown) <= {"id", "display_name"}:
                ids = {row[name] for row in rows if row[name]}
                wanted.setdefault(field.comodel_name, set()).update(ids)  # type: ignore[attr-defined]
        parts = []
        for model, ids in wanted.items():
            comodel = self.env[model]
            columns = comodel._columns_behind(["display_name"])
            field = comodel._fields[columns[0]] if len(columns) == 1 else None
            if field is None or field.type != "char" or field.per_company:
                continue
            cached = self.env.transaction.cache[field]
            missing = sorted(i for i in ids if type(i) is int and i not in cached)
            allowed, rule = comodel._access_info("read")
            if missing and allowed:
                parts.append((comodel, field, missing, rule))
        if len(parts) < 2:
            return
        selects = []
        for index, (comodel, field, missing, rule) in enumerate(parts):
            query = Query(comodel)
            condition = parse([("id", "in", missing)])
            column = query.table.c[field.name]
            selects.append(query.select(
                [sa.literal(index).label("part"), query.table.c.id.label("id"),
                 (sa.cast(column, sa.Text) if field.translate else column).label("name")],
                condition if rule is None else And((condition, rule)), order=False,
            ))  # fmt: skip
        found: list[list[int]] = [[] for _part in parts]
        linked: Any = self.env.cr.execute(sa.union_all(*selects)).all()
        for index, id_, value in linked:
            field = parts[index][1]
            if field.translate and value is not None:
                value = json.loads(value)
            found[index].append(id_)
            if id_ not in self.env.transaction.tocompute.get(field, ()):
                self.env.transaction.cache[field].setdefault(id_, field.convert_from_column(value))
        for (comodel, *_rest), ids in zip(parts, found, strict=True):
            comodel._mark_seen(ids)

    @api.readonly
    def search_read_spec(
        self,
        spec: Mapping[str, Any],
        domain: Any = None,
        offset: int = 0,
        limit: int | None = None,
        order: str | None = None,
        count_limit: int | None = None,
    ) -> dict[str, Any]:
        """``{"length": total, "records": [...]}``: a search and :meth:`read_spec` of a page.
        ``count_limit`` caps the count (large tables); with 0 there is no count, and no query
        for one: ``length`` is that of the page."""
        names = _spec_names(self, spec)
        columns = [
            n for n in names
            if n != "id" and self._fields[n].column and self._fields[n].type != "binary"
        ]  # fmt: skip
        # the page's columns come with the search (one query), read_spec finds them cached; the
        # private column behind custom fields is asked for by their names
        columns += [n for n in names if self._fields[n].keyed]
        columns += [n for n in self._columns_behind(names) if n != custom_fields.COLUMN]
        records = self.search_fetch(domain or [], columns, offset=offset, limit=limit, order=order)
        rows = records.read_spec(spec)
        if count_limit == 0:
            length = len(rows)
        elif limit is not None and (len(rows) == limit or (offset and not rows)):
            length = self.search_count(domain or [], limit=count_limit)
        else:
            length = offset + len(rows)
        return {"length": length, "records": rows}

    def save(
        self,
        values: Mapping[str, Any],
        spec: Mapping[str, Any] | None = None,
        version: str | None = None,
    ) -> list[dict[str, Any]]:
        """Write ``values`` to the records, or create a record when there are none, then
        return :meth:`read_spec` of them (``spec`` default: just the ids).

        With the ``version`` a record was read with (``__version`` of :meth:`read_spec`), the
        write is refused when somebody changed the record since: the :class:`ConflictError`
        carries who did (``user``) and the ``values`` the record has now, as ``spec`` asks."""
        if not isinstance(values, Mapping):
            raise ValueError("values must be an object")
        if self and version is not None:
            self._check_version(version, spec)
        if self:
            self.write(values)
            records = self
        else:
            records = self.create(dict(values))
        return records.read_spec(spec or {"id": {}})

    @api.private
    def _versions(self, *, lock: bool = False) -> dict[int, str | None]:
        """``{id: version}``: when and by whom each record was last written, as one text (None
        for models that do not log it). ``lock=True`` keeps others from writing the records
        until the transaction ends."""
        model: Any = self
        ids = [id_ for id_ in model._ids if type(id_) is int]
        if not model._log_access or not ids:
            return dict.fromkeys(ids)
        if not lock:  # read with the record's other columns
            return {rec.id: f"{rec.write_date}/{rec.write_uid.id or None}" for rec in model.sudo()}
        model.flush_recordset()
        table = model._sa_table
        stmt = sa.select(table.c.id, table.c.write_date, table.c.write_uid)
        stmt = stmt.where(in_ids(table.c.id, ids)).order_by(table.c.id).with_for_update()
        rows = self.env.cr.execute(stmt).all()
        return {row.id: f"{row.write_date}/{row.write_uid}" for row in rows}

    @api.private
    def _check_version(self, version: str, spec: Mapping[str, Any] | None) -> None:
        model: Any = self
        model.ensure_one()
        model.check_access("write")
        if model._versions(lock=True).get(model.id) == version:
            return
        model.invalidate_recordset()
        [values] = self.read_spec(spec or {"id": {}})
        user = model.sudo().write_uid
        name = user.display_name if user else None
        raise ConflictError(
            _("{value} changed this record while you were editing it.", value=name or "Someone"),
            {"user": name, "values": values},
        )

    @api.readonly
    def export_data(self, fields: Sequence[str], local: bool = False) -> list[list[Any]]:
        """Rows of these records' values for the field paths ``fields`` (``customer_id/name``,
        ``id`` for the external id …; :mod:`modora.orm.data_exchange`). Datetimes are in UTC,
        with ``local`` in the time zone of the user, as files have them."""
        from modora.orm.data_exchange import export_rows

        self.check_access("read")
        records: Any = self
        rows = export_rows(records, list(fields), self.env.zone if local else None)
        if "sys.audit" in self.env.registry:
            label = self._description or self._name
            self.env["sys.audit"]._log(
                "export", f"Exported {len(rows)} {label} records", model=self._name,
                values={"count": len(rows), "fields": list(fields), "ids": self.ids[:1000]},
            )  # fmt: skip
        return rows

    @api.readonly
    def importable_fields(self) -> list[dict[str, Any]]:
        """The fields an import may fill (stored, writable), with ``id`` (external id)."""
        from modora.orm.data_exchange import importable_fields

        model: Any = self
        return importable_fields(model)

    def load(
        self,
        fields: Sequence[str | None],
        rows: Sequence[Sequence[Any]],
        options: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Create or update records from ``rows``, all or nothing; returns ``{"ids",
        "created", "updated", "messages"}`` (:mod:`modora.orm.data_exchange`)."""
        from modora.orm.data_exchange import load_rows

        model: Any = self
        return load_rows(model, list(fields), rows, options=dict(options or {}), first_row=1)

    @api.private
    def _records_named(self, names: Sequence[str]) -> dict[str, list[int]]:
        """What the cells of an import mean: the ids of the records with each of ``names``,
        those without one left out. Models whose records are shown as more than their name
        (``[CODE] Name``) find them by that too, so that an export can be imported again."""
        rec_name = self._rec_name or ("name" if "name" in self._fields else None)
        if rec_name is None or rec_name not in self._fields:
            raise UserError(
                _("{comodel} records cannot be found by name; use /id.", comodel=self._name)
            )
        found: dict[str, list[int]] = {}
        for match in self.search_read([(rec_name, "in", list(names))], [rec_name]):
            found.setdefault(match[rec_name], []).append(match["id"])
        return found

    def name_search(
        self, name: str = "", domain: Any = None, operator: str = "ilike", limit: int | None = 100
    ) -> list[list[Any]]:
        """``[[id, display_name], …]`` of the records whose name matches ``name``."""
        conditions = list(domain or [])
        rec_name = self._rec_name
        if name:
            if not rec_name or not self._fields[rec_name].store:
                raise ValueError(f"{self._name} has no searchable name field")
            conditions.append((rec_name, operator, name))
        rows = self.search_read(conditions, ["display_name"], limit=limit)
        return [[row["id"], row["display_name"]] for row in rows]

    @api.private
    def _find_text(self, text: str, limit: int = 5) -> list[dict[str, Any]]:
        """The records whose ``_search_fields`` hold every word of ``text``, best first:
        ``{"id", "name", "detail"}``, the detail being the value that matched when the name
        does not show it. A word needs :data:`~modora.orm.search_index.MIN_WORD` letters for
        the index to serve; without one that long nothing is searched."""
        words = tuple(dict.fromkeys(text.lower().split()))[:8]
        if not self._search_fields or max(map(len, words), default=0) < MIN_WORD:
            return []
        names = list(self._search_fields)
        # enough to rank: with an order, the database would sort every match first
        found = self.search_fetch(Matches(words), [*names, "display_name"], limit=100, order=False)
        ranked: list[tuple[tuple[int, int, str], dict[str, Any]]] = []
        for row in found.read([*names, "display_name"]):
            name = row["display_name"] or ""
            low = name.lower()
            detail = next(
                (value for key in names if (value := row[key]) and value not in name
                 and any(word in value.lower() and word not in low for word in words)),
                None,
            )  # fmt: skip
            starts = low.startswith(words[0]) or any(
                (row[key] or "").lower().startswith(words[0]) for key in names
            )
            rank = (0 if starts else 1, 0 if detail is None else 1, low)
            ranked.append((rank, {"id": row["id"], "name": name, "detail": detail}))
        ranked.sort(key=lambda pair: pair[0])
        return [row for _rank, row in ranked[:limit]]

    def name_create(self, name: str) -> list[Any]:
        """Create a record from just its name (the name field of ``_rec_name``), with the
        defaults for the rest: ``[id, display_name]``. A relation field's "Create" uses it."""
        rec_name = self._rec_name
        if not rec_name or rec_name not in self._fields or not self._fields[rec_name].store:
            raise ValueError(f"{self._name} has no name field to create a record from")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("a name is needed to create a record")
        record = self.create({rec_name: name.strip()})
        return [record.id, record.display_name]

    @api.readonly
    def aggregate_spec(
        self,
        aggregate: str = "__count",
        domain: Any = None,
        date: str | None = None,
        period: Sequence[str] | None = None,
        previous: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        """``{"value": number}``: an ``aggregate`` (as :meth:`read_group` takes them) of the
        records of ``domain``. With ``date`` (a date field) and ``period``, a ``[from,
        until)`` pair, that of the records of the period, and with ``previous``, the pair of
        an earlier period, also its number (``"previous"``), all in one query."""
        if date is None:
            row = self.read_group(domain, [], [aggregate])[0]
            return {"value": row[aggregate]}
        for pair in (period, previous):
            if not isinstance(pair, list | tuple | None) or (pair is not None and len(pair) != 2):
                raise ValueError("a period is a pair of dates: its start and the end after it")
        if not period:
            raise ValueError("a date field needs a period")
        periods = {"value": period} | ({"previous": previous} if previous else {})
        return self._aggregate_periods(domain, aggregate, date, periods)

    def _with_lanes(
        self,
        domain: list[Any],
        groupby: Sequence[str],
        aggregates: Sequence[str],
        groups: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """``groups`` in the order of the lanes of the first field (:class:`~.fields.Many2one`),
        with an empty group for each lane without records; other values come after them."""
        first = groupby[0]
        method = getattr(self._fields.get(first), "lanes", None)
        if not method:
            return groups
        order = {id_: index for index, id_ in enumerate(getattr(self, method)(domain).ids)}
        for id_ in order.keys() - {group[first] for group in groups}:
            empty: dict[str, Any] = dict.fromkeys(groupby)
            empty |= {name: 0 if name == "__count" else None for name in aggregates}
            groups.append({**empty, first: id_})
        return sorted(groups, key=lambda group: order.get(group[first], len(order)))

    @api.readonly
    def read_group_spec(
        self,
        domain: Any,
        groupby: Sequence[str],
        aggregates: Sequence[str] = ("__count",),
        order: str | None = None,
        limit: int | None = None,
        offset: int = 0,
        lanes: bool = False,
        count: bool = True,
    ) -> dict[str, Any]:
        """``{"groups": [...], "length": n}``: :meth:`read_group` with Many2one groups as
        ``{"id", "display_name"}`` (and ``"place"``, their order, for a field with lanes) and a ``"__domain"`` that selects each group's records.
        ``length`` counts the groups past the ``limit`` too, which reads them all once more;
        with ``count=False`` it counts those returned.
        With ``lanes`` (a board), the groups follow the ``lanes`` of the first field, those
        without records included with a count of 0."""
        domain = list(domain or [])
        groups = self.read_group(domain, groupby, aggregates, order, limit, offset)
        if lanes and groupby:
            groups = self._with_lanes(domain, groupby, aggregates, groups)
        for spec in groupby:
            name, _, granularity = spec.partition(":")
            field = self._fields[name]
            if field.type == "many2one" and not granularity:
                ids = list(dict.fromkeys(g[spec] for g in groups if g[spec]))
                comodel = self.env[field.comodel_name]
                labels = {
                    r["id"]: r["display_name"] for r in comodel.browse(ids).read(["display_name"])
                }
                places: dict[int, dict[str, int]] = {}
                if (
                    getattr(field, "lanes", None) and not lanes
                ):  # columns in an order of their own elsewhere too
                    found = comodel.with_context(active_test=False).search([("id", "in", ids)])
                    places = {id_: {"place": place} for place, id_ in enumerate(found.ids)}
                for group in groups:
                    value = group[spec]
                    group[spec] = (
                        {"id": value, "display_name": labels.get(value), **places.get(value, {})}
                        if value else None
                    )  # fmt: skip
        for group in groups:
            conditions = list(domain)
            for spec in groupby:
                conditions += _group_conditions(spec, group[spec])
            group["__domain"] = conditions
        if count and limit is not None and (len(groups) == limit or offset):
            length = len(self.read_group(domain, groupby, ["__count"]))
        else:
            length = offset + len(groups)
        return {"groups": groups, "length": length}

    @api.readonly
    def read_board(
        self,
        spec: Mapping[str, Any],
        domain: Any,
        groupby: Sequence[str],
        aggregates: Sequence[str] = ("__count",),
        limit: int = 40,
        order: str | None = None,
        folded: Sequence[Any] = (),
    ) -> dict[str, Any]:
        """A board in one request: the groups of :meth:`read_group_spec` with lanes, and under
        ``"columns"`` the first ``limit`` records of each value of the first field, as
        ``{"value": id or value, "records": [...]}`` read with ``spec``. Columns without records
        and those whose value is in ``folded`` are left out."""
        if type(limit) is not int or not 0 < limit <= 1000 or not groupby:
            raise ValueError("a board needs a field to group by and a limit from 1 to 1000")
        names = _spec_names(self, spec)
        self.check_access("read")
        self._check_field_access(names, "read")
        domain = list(domain or [])
        result = self.read_group_spec(domain, groupby, aggregates, lanes=True)
        first = groupby[0]
        shown: dict[Any, list[Any]] = {}
        counts: dict[Any, int] = {}
        for group in result["groups"]:
            value = group[first]["id"] if isinstance(group[first], dict) else group[first]
            if group.get("__count", 1) and value not in folded:
                shown.setdefault(value, _group_conditions(first, value))
                counts[value] = counts.get(value, 0) + group.get("__count", limit + 1)
        if not shown:
            return {**result, "columns": []}
        columns = [
            self._fields[n] for n in names
            if n != "id" and self._fields[n].column and self._fields[n].type != "binary"
        ]  # fmt: skip
        columns += [self._fields[n] for n in self._columns_behind(names)]
        model: Any = self
        parts = []
        # Columns that show all they have are read without a limit, together where the field has a
        # column to tell them apart. With a limit the database goes through a column in its order
        # until it has enough, which for the few of many it shows is all of it.
        whole = [value for value in shown if counts[value] <= limit]
        group_field = self._fields.get(first)
        alike = [
            value for value in whole
            if value is not None and group_field is not None and group_field.column
            and group_field.type in ("many2one", "selection") and not group_field.per_company
        ]  # fmt: skip
        index_of = {value: index for index, value in enumerate(shown)}
        reads: list[tuple[list[Any], Any, int | None]] = [
            (conditions, index_of[value], None if value in whole else limit)
            for value, conditions in shown.items()
            if value not in alike
        ]
        if alike:
            reads.append(([(first, "in", alike)], alike, None))
        for conditions, of, most in reads:
            query = Query(model)
            selected = [query.table.c.id, *(query.table.c[x.name] for x in columns)]
            if of is alike:
                found_in = {value: index_of[value] for value in alike}
                selected.insert(0, sa.case(found_in, value=query.table.c[first]).label("part"))
            else:
                selected.insert(0, sa.literal(of).label("part"))
            node = self._search_node([*domain, *conditions])
            cards = query.select(selected, node, order, most).subquery()
            rest = [column for column in cards.c if column.name != "part"]
            place = sa.func.row_number().over().label("place")
            parts.append(sa.select(cards.c.part, place, *rest))
        rows: Any = self.env.cr.execute(sa.union_all(*parts)).all()
        rows = sorted(rows, key=lambda row: (row[0], row[1]))
        records = self._from_rows(columns, [row[2:] for row in rows])
        read = records.read_spec(spec)
        found: list[list[Any]] = [[] for _value in shown]
        for row, values in zip(rows, read, strict=True):
            found[row[0]].append(values)
        return {**result, "columns": [
            {"value": value, "records": cards} for value, cards in zip(shown, found, strict=True)
        ]}  # fmt: skip
