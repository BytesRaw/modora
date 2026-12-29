# SPDX-License-Identifier: Apache-2.0
"""The customizations of a database as an addon (ARCHITECTURE §6.6).

:func:`export` writes what was made in the client (custom fields, changed screens, actions on
records, automation rules, menus, and scripts when asked) as the files of a normal addon, which
``modora module install`` installs in another database.

The files name every record by its external id and hold no database id. What cannot be named so
is left out whole, and told in ``Export.left_out``: a rule without one of its steps, or a menu
without its groups, would do something else than the one that was made.
"""

from __future__ import annotations

import copy
import keyword
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from modora import _, __version__
from modora.addons.studio import operations as ops
from modora.data import Format, Record, Ref
from modora.exceptions import UserError, ValidationError
from modora.orm import Environment
from modora.orm import custom_fields as cf

__all__ = ["Export", "export", "write"]

_NAME = re.compile(r"[a-z][a-z0-9_]*\Z")
_WIDTH = 96

# the fields of each kind of record that are exported; the others belong to the database
_CUSTOM_FIELD = ("model", "string", "name", "field_type", "help", "selection", "relation",
                 "inverse_name", "related", "currency_field", "formula", "live", "required",
                 "readonly", "unique", "default_value", "indexed", "sequence")  # fmt: skip
_ACTION = ("name", "type", "res_model", "view_mode", "domain", "context", "target", "url",
           "method", "condition", "in_list", "in_form", "group_ids", "run_as", "confirm", "tag",
           "help", "report", "path", "from_model")  # fmt: skip
_RULE = ("name", "active", "sequence", "model", "trigger", "write_fields", "event_name",
         "date_field", "offset", "offset_unit", "domain", "batch_size")  # fmt: skip
_SCRIPT = ("name", "active", "model", "note", "code", "time_limit")


class Unnamed(Exception):
    """Something the addon would need has no external id."""


@dataclass
class Export:
    """The files of the addon by path, and what is not in them, with the reason."""

    name: str
    files: dict[str, str]
    left_out: list[str]
    counts: dict[str, int] = field(default_factory=dict)


# ---------------------------------------------------------------- Python source
def _source(value: Any, indent: int = 0) -> str:
    """``value`` as Python source, wrapped where it is long."""
    flat = _flat(value)
    if len(flat) + indent <= _WIDTH:
        return flat
    pad, inner = " " * indent, " " * (indent + 4)
    if isinstance(value, Record):
        parts = [repr(value.xml_id), repr(value.model), _source(dict(value.values), indent)]
        return f"Record({parts[0]}, {parts[1]}, {parts[2]})"
    if isinstance(value, Mapping):
        body = "".join(f"{inner}{k!r}: {_source(v, indent + 4)},\n" for k, v in value.items())
        return f"{{\n{body}{pad}}}"
    if isinstance(value, list):
        return "[\n" + "".join(f"{inner}{_source(v, indent + 4)},\n" for v in value) + f"{pad}]"
    if isinstance(value, str) and "\n" in value:
        lines = value.splitlines(keepends=True)
        return "(\n" + "".join(f"{inner}{line!r}\n" for line in lines) + f"{pad})"
    return flat


def _flat(value: Any) -> str:
    if isinstance(value, Ref):
        return f"Ref({value.xml_id!r})"
    if isinstance(value, Format):
        return f"Format({value.text!r}, {_flat(list(value.values))})"
    if isinstance(value, Record):
        return f"Record({value.xml_id!r}, {value.model!r}, {_flat(dict(value.values))})"
    if isinstance(value, Mapping):
        return "{" + ", ".join(f"{k!r}: {_flat(v)}" for k, v in value.items()) + "}"
    if isinstance(value, _Set):
        return f"[Command.set({_flat(value.refs)})]"
    if isinstance(value, _Steps):
        made = "".join(f", Command.create({_flat(step)})" for step in value.steps)
        return f"[Command.clear(){made}]"
    if isinstance(value, list | tuple):
        return "[" + ", ".join(map(_flat, value)) + "]"
    if value is None or isinstance(value, bool | int | float | str):
        return repr(value)
    raise TypeError(f"{value!r} has no place in a data file")


@dataclass(frozen=True)
class _Set:
    """The commands that set records named by external ids."""

    refs: list[Ref]


@dataclass(frozen=True)
class _Steps:
    """The steps of a rule or an action: written again on each upgrade."""

    steps: list[dict[str, Any]]


# ---------------------------------------------------------------- collecting
class _Collector:
    def __init__(self, env: Environment, name: str, scripts: bool) -> None:
        self.env = env(su=True, context={"active_test": False, "lang": "en_US"})
        self.name = name
        self.scripts = scripts
        self.depends: set[str] = {"base"}
        self.records: dict[str, list[Record]] = {}
        self.left_out: list[str] = []
        self.taken: set[str] = set()
        self.xml_ids: dict[tuple[str, int], str] = {}  # known or given here
        self._known: dict[str, dict[int, str]] = {}
        self._later: list[Any] = []

    # -------------------------------------------------------- names
    def known(self, model: str) -> dict[int, str]:
        """The external ids of the records of ``model`` that modules made (one query)."""
        found = self._known.get(model)
        if found is None:
            rows = self.env["sys.external_id"].search_read(
                [("model", "=", model)], ["module", "name", "res_id"]
            )
            found = self._known[model] = {
                row["res_id"]: f"{row['module']}.{row['name']}" for row in rows
            }
        return found

    def own(self, model: str, domain: Iterable[Any] = ()) -> Any:
        """The records of ``model`` that people made."""
        others = [*self.known(model), *self.kept(model)]
        return self.env[model].search([("id", "not in", others), *domain])

    def kept(self, model: str) -> list[int]:
        """The windows and menus that a record of an app keeps for itself (the menu of a
        pipeline): whoever has such a record has them already."""
        if model not in ("sys.action", "sys.menu"):
            return []
        found: list[int] = []
        for link in self.env.registry.fields_referencing.get(model, ()):
            if link.type == "many2one" and link.column and link.readonly and (
                not link.model_name.startswith(("sys.", "studio."))
            ):  # fmt: skip
                rows = self.env[link.model_name].search([(link.name, "!=", False)])
                found += rows.mapped(link.name).ids
        return found

    def ref(self, model: str, res_id: int) -> Ref:
        xml_id = self.xml_ids.get((model, res_id))
        if xml_id is None:
            xml_id = self.known(model).get(res_id)
            if xml_id is None:
                record = self.env[model].browse(res_id).exists()
                what = self.env[model]._description or model
                raise Unnamed(
                    f"{what} “{record.display_name}” was made in this database"
                    if record else f"a record of {what} that is gone"
                )  # fmt: skip
            self.depends.add(xml_id.partition(".")[0])
        return Ref(xml_id)

    def give(self, record: Any, *words: str) -> str:
        """An external id for ``record``, made from ``words``."""
        text = "_".join(words).lower().replace(".", "_")
        base = re.sub(r"[^a-z0-9]+", "_", text).strip("_")[:80] or record._name.replace(".", "_")
        name, number = base, 1
        while name in self.taken:
            number += 1
            name = f"{base}_{number}"
        self.taken.add(name)
        self.xml_ids[(record._name, record.id)] = name
        return name

    def add(self, file: str, record: Record) -> None:
        self.records.setdefault(file, []).append(record)

    def leave(self, what: str, why: Exception) -> None:
        self.left_out.append(f"{what}: {why}")

    def model(self, name: str) -> Any:
        """The model ``name``, whose module the addon then needs."""
        if name not in self.env.registry:
            raise Unnamed(f"the model {name} is not installed any more")
        model = self.env[name]
        if module := model._module:
            self.depends.add(module)
        return model

    def path(self, model: Any, path: str) -> Any:
        """The last field of ``path``; the modules of its fields are needed."""
        found = None
        for part in path.split("."):
            found = model._fields.get(part) if model is not None else None
            if found is None:
                return None
            if found.module and not found.custom:
                self.depends.add(found.module)
            target = getattr(found, "comodel_name", None)
            model = self.env[target] if target else None
        return found

    # -------------------------------------------------------- values
    def value(self, field_: Any, model: Any, value: Any) -> Any:
        """``value`` of a field with record ids as references."""
        target = model._name if field_.name == "id" else getattr(field_, "comodel_name", None)
        if not target or value is None or isinstance(value, bool | str):
            return value
        if isinstance(value, list | tuple):
            return [self.value(field_, model, one) for one in value]
        return self.ref(target, value)

    def domain(self, model: Any, domain: Any) -> Any:
        """``domain`` with record ids as references; expression texts stay as they are."""
        if not isinstance(domain, list | tuple):
            return domain
        found = []
        for term in domain:
            if isinstance(term, list | tuple) and len(term) == 3 and isinstance(term[0], str):
                path, operator, value = term
                last = self.path(model, path)
                holder = model
                for part in path.split(".")[:-1]:
                    holder = holder[part]
                if operator in ("any", "not any") and last is not None:
                    value = self.domain(self.env[last.comodel_name], value)
                elif last is not None:
                    value = self.value(last, holder, value)
                found.append([path, operator, value])
            else:
                found.append(term)
        return found

    def values(self, model: Any, values: Any) -> Any:
        """Field values of ``model`` with record ids as references."""
        if not isinstance(values, Mapping):
            return values
        found = {}
        for name, value in values.items():
            field_ = self.path(model, name)
            found[name] = self.value(field_, model, value) if field_ is not None else value
        return found

    def groups(self, ids: Iterable[int]) -> _Set:
        return _Set([self.ref("auth.group", one) for one in ids])

    # -------------------------------------------------------- what is exported
    def custom_fields(self) -> None:
        registry = self.env.registry
        built = cf.build(registry, cf.load(registry, self.env.cr))
        place = {key: index for index, key in enumerate(built)}  # after what each one reads
        rows = self.own("sys.custom_field")
        for row in rows.sorted(lambda one: place.get((one.model, one.name), len(place))):
            values = {name: row[name] for name in _CUSTOM_FIELD if row[name]}
            try:
                self.model(row.model)
                if row.relation:
                    self.model(row.relation)
                made = built[row.model, row.name]
                if made.problem:
                    raise Unnamed(made.problem)
                for step in cf.reads(registry, made.made) if made.made else ():
                    self.model(step.model_name)
                    if step.module and not step.custom:
                        self.depends.add(step.module)
                if row.group_ids:
                    values["group_ids"] = self.groups(row.group_ids.ids)
            except Unnamed as why:
                self.leave(f"Field {row.string}", why)
                continue
            name = self.give(row, "field", row.model, row.name.removeprefix("custom_"))
            self.add("fields", Record(name, row._name, values))

    def screens(self) -> None:
        for row in self.env["studio.customization"].search([]):
            broken = [one["operation"] for one in row.broken or []]
            operations = [one for one in row.operations or [] if one not in broken]
            if not operations:
                continue
            for one in row.broken or []:
                self.leave(f"Screen {row.title}, {one['change']}", ValueError(one["reason"]))
            view = row.view_id
            self.model(row.model)
            maker = row._maker()
            plain = row._original(row.model, row.type, view, False)
            operations = self.own_places(row, operations)
            arch = maker.make(copy.deepcopy(plain), operations, {})[0]
            made = {one.button: one for one in self.env["sys.action"].search(
                [("customization_id", "=", row.id)])}  # fmt: skip
            fitting: list[dict[str, Any]] = []
            actions: dict[str, str] = {}  # of the buttons
            for operation in operations:
                place = ops.item_of(operation).get("in")
                try:
                    model = self.model(maker.model_at(arch, place))
                    if operation["op"] == "own":
                        self.model(maker.comodel(arch, operation["item"]))
                    exported = self.operation(self.about(arch, model, operation), operation)
                    if button := ops.buttons([operation]):
                        actions |= self.button(model, made, *button.popitem())
                    fitting.append(exported)
                except Unnamed as why:
                    self.leave(f"Screen {row.title}, {ops.describe(operation)}", why)
            family = self.env["sys.view"].search([("model", "=", row.model),
                                                  ("type", "=", row.type)])  # fmt: skip
            for one in family:  # the parts of others the changes may be about
                if xml_id := self.known("sys.view").get(one.id):
                    self.depends.add(xml_id.partition(".")[0])
            self.view(view)
            if not fitting:
                continue
            name = self.give(row, "changes", row.model, row.type)
            self.add("views", Record(name, "sys.view", {
                "name": f"{self.name}.{name}", "model": row.model, "type": row.type,
                "mode": "extension", "inherit_id": self.ref("sys.view", view.id),
                "arch": self.tree(maker.make(plain, fitting, actions)[1].to_json()),
            }))  # fmt: skip

    def view(self, view: Any) -> str:
        """The external id of a primary view, which is exported when no module has it."""
        if xml_id := self.known("sys.view").get(view.id):
            self.depends.add(xml_id.partition(".")[0])
            return xml_id
        if ("sys.view", view.id) not in self.xml_ids:
            self.model(view.model)
            name = self.give(view, "view", view.model, view.type)
            self.add("views", Record(name, "sys.view", {
                "name": f"{self.name}.{name}", "model": view.model, "type": view.type,
                "priority": view.priority, "arch": view.arch,
            }))  # fmt: skip
        return self.xml_ids["sys.view", view.id]

    def about(self, arch: Any, model: Any, operation: Mapping[str, Any]) -> Any:
        """The model that a changed number, chart or list of a dashboard is about; for any
        other node the ``model`` of its view."""
        item = ops.item_of(operation)
        if operation["op"] != "change" or item["tag"] not in ("kpi", "tile"):
            return model
        node = next((one for one in arch.iter()
                     if (one.tag, one.attrs.get("name")) == (item["tag"], item.get("name"))), None)  # fmt: skip
        name = node.attrs.get("model") if node is not None else None
        return self.model(name) if name else model

    def offers(self) -> None:
        """The views offered beside the lists and boards of the modules' actions."""
        for model in sorted(set(self.env["studio.customization"].search([]).mapped("model"))):
            more = self.env["sys.action"]._more_views(model)
            if not more:
                continue
            known = self.known("sys.action")
            rows = self.env["sys.action"].search(
                [("type", "=", "window"), ("res_model", "=", model), ("id", "in", list(known))]
            )  # fmt: skip
            for row in rows:
                if (mode := self.with_views(row, more)) != row.view_mode:
                    self.add("actions", Record(self.ref(row._name, row.id).xml_id, row._name,
                                               {"view_mode": mode}))  # fmt: skip

    def with_views(self, row: Any, more: Iterable[str]) -> str | None:
        """The types of views of a window action with those the studio offers."""
        types = [part.strip() for part in (row.view_mode or "").split(",")]
        if not {"list", "kanban"} & set(types):
            return row.view_mode
        return ",".join([*types, *(type_ for type_ in more if type_ not in types)])

    def own_places(self, row: Any, operations: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """``operations``, with the custom fields the view shows by itself put on it first when
        one of them is changed: an addon's view cannot name what is there by itself."""
        primary = row.view_id
        seen, plain = (
            row._original(row.model, row.type, primary, custom) for custom in (True, False)
        )
        there = {(node.tag, node.attrs.get("name")) for node in plain.iter()}
        nodes = {key: node for node in seen.iter()
                 if (key := (node.tag, node.attrs.get("name"))) not in there}  # fmt: skip
        used = {(one.get("tag"), one.get("name")) for operation in operations
                for one in (operation.get("item"), operation.get("target")) if one}  # fmt: skip
        if not used & nodes.keys():
            return operations
        put = [{"op": "add", "node": node.to_json(), "target": {"tag": "custom_fields"},
                "position": "before"} for node in nodes.values()]  # fmt: skip
        # one that is removed would show by itself again
        hidden = "column_invisible" if row.type == "list" else "invisible"
        return put + [
            {"op": "change", "item": one["item"], "set": {hidden: True}}
            if one["op"] == "remove" and (one["item"]["tag"], one["item"].get("name")) in nodes
            else one
            for one in operations
        ]  # fmt: skip

    def operation(self, model: Any, operation: Mapping[str, Any]) -> dict[str, Any]:
        """``operation`` with conditions and filters that hold no record id."""
        found = copy.deepcopy(dict(operation))

        def condition(value: Mapping[str, Any], refs: list[Ref]) -> str:
            return ops.expression(self.domain(model, value["when"]), _placeholder(refs))

        def settle(attrs: dict[str, Any], model: Any = model) -> None:
            only, hidden = attrs.pop("only", None), attrs.get("invisible")
            if isinstance(only, Mapping) and hidden is not True:
                # one expression: hidden, or not among the records the button is for
                refs: list[Ref] = []
                text = f"not ({condition(only, refs)})"
                if isinstance(hidden, Mapping):
                    text = f"({condition(hidden, refs)}) or {text}"
                attrs["invisible"] = self.text(text, refs)
            for key, value in attrs.items():
                if key in ops.CONDITIONS and isinstance(value, Mapping):
                    refs = []
                    attrs[key] = self.text(condition(value, refs), refs)
                elif key == "domain":
                    attrs[key] = self.later(self.domain(model, value))
            for name in (attrs.get("name"), attrs.get("field")):
                if isinstance(name, str):
                    self.path(model, name)

        def walk(node: dict[str, Any], model: Any = model) -> None:
            if node["tag"] in ("kpi", "tile"):
                if node["attrs"].get("model"):
                    model = self.model(node["attrs"]["model"])
                for name in (node["attrs"].get("measure"), node["attrs"].get("date")):
                    if name:
                        self.path(model, name)
            settle(node["attrs"], model)
            for child in node["children"]:
                walk(child, model)

        if found["op"] == "add":
            walk(found["node"])
        elif found["op"] == "change":
            settle(found["set"])
        return found

    def text(self, text: str, refs: list[Ref]) -> str:
        """An expression written with :func:`_placeholder`, as it stands in a view."""
        return self.later(Format(text, tuple(refs))) if refs else text.format()

    def button(
        self, model: Any, made: Mapping[str, Any], name: str, attrs: Mapping[str, Any]
    ) -> dict[str, str]:
        """The action of a button of the studio, by the button's name: exported with it, or the
        one that existed."""
        does = attrs["does"]
        if does["kind"] == "action":
            xml_id = self.ref("sys.action", does["action"]).xml_id
        else:
            row = made[name]
            values = self.action(row)
            if link := does.get("link"):
                # written again: its text holds the ids of the records it compares with
                target = self.model(does["model"])
                self.path(target, link)
                one = target._fields[link].type == "many2one"
                refs: list[Ref] = []
                write = _placeholder(refs)
                terms = [f"['{link}', '=', active_id]" if one
                         else f"['{link}', 'in', [active_id]]",
                         *map(write, self.domain(target, does.get("domain") or []))]  # fmt: skip
                text = f"[{', '.join(terms)}]"
                values["domain"] = Format(text, tuple(refs)) if refs else text.format()
            xml_id = self.give(row, "button", model._name, row.name)
            self.add("actions", Record(xml_id, row._name, values))
        return {name: xml_id if "." in xml_id else f"{self.name}.{xml_id}"}

    def later(self, value: Any) -> str:
        """What stands for ``value`` in a view, which holds no references, until it is written."""
        self._later.append(value)
        return f"\0{len(self._later) - 1}"

    def tree(self, node: Any) -> Any:
        """A stored view with the values kept for :meth:`later`."""
        if isinstance(node, Mapping):  # nothing, in ``set``, takes a setting off
            return {key: self.tree(value) if key != "set" else
                    {name: self.tree(one) for name, one in value.items()}
                    for key, value in node.items() if value is not None}  # fmt: skip
        if isinstance(node, list):
            return [self.tree(one) for one in node]
        if isinstance(node, str) and node.startswith("\0"):
            return self._later[int(node[1:])]
        return node

    def write_scripts(self) -> None:
        for row in self.own("sys.script"):
            if not self.scripts:
                self.leave(f"Script {row.name}", ValueError("scripts are exported when asked for"))
                continue
            try:
                if row.model:
                    self.model(row.model)
            except Unnamed as why:
                self.leave(f"Script {row.name}", why)
                continue
            values = {name: row[name] for name in _SCRIPT if row[name] or name == "active"}
            self.add("scripts", Record(self.give(row, "script", row.name), row._name, values))

    def steps(self, model: Any, steps: Any) -> _Steps:
        found = []
        for step in steps:
            if step.kind == "webhook":
                raise Unnamed("it calls a webhook, whose address and secret stay here")
            values: dict[str, Any] = {"sequence": step.sequence, "kind": step.kind}
            if step.kind == "set_values":
                values["values"] = self.values(model, step["values"])
            elif step.kind == "call_method":
                values["method"] = step.method
            else:
                if ("sys.script", step.script_id.id) not in self.xml_ids:
                    raise Unnamed(f"it runs the script {step.script_id.name}, not exported")
                values["script_id"] = self.ref("sys.script", step.script_id.id)
            found.append(values)
        return _Steps(found)

    def action(self, row: Any) -> dict[str, Any]:
        """The values of an action of this database."""
        model = self.model(row.res_model) if row.res_model else None
        about = self.model(row.from_model) if row.from_model else model
        values = {name: row[name] for name in _ACTION if row[name] not in (None, False, "")}
        for name in ("in_list", "in_form"):
            values[name] = row[name]
        for name, records in (("domain", model), ("condition", about)):
            if name in values and records is not None:
                values[name] = self.domain(records, values[name])
        values.pop("group_ids", None)
        if row.type == "window" and row.res_model and not row.customization_id:
            more = self.env["sys.action"]._more_views(row.res_model)
            values["view_mode"] = self.with_views(row, more)
        if row.view_id:
            values["view_id"] = Ref(self.view(row.view_id))
        if row.group_ids:
            values["group_ids"] = self.groups(row.group_ids.ids)
        if row.step_ids:
            values["step_ids"] = self.steps(model, row.step_ids)
        return values

    def actions(self) -> None:
        for row in self.own("sys.action", [("customization_id", "=", False)]):
            try:
                values = self.action(row)
            except Unnamed as why:
                self.leave(f"Action {row.name}", why)
                continue
            self.add("actions", Record(self.give(row, "action", row.name), row._name, values))

    def rules(self) -> None:
        for row in self.own("sys.automation_rule"):
            try:
                model = self.model(row.model)
                values = {name: row[name] for name in _RULE if row[name] not in (None, False, "")}
                values["active"] = row.active
                if "domain" in values:
                    values["domain"] = self.domain(model, values["domain"])
                values["action_ids"] = self.steps(model, row.action_ids)
            except Unnamed as why:
                self.leave(f"Automation rule {row.name}", why)
                continue
            self.add("rules", Record(self.give(row, "rule", row.name), row._name, values))

    def menus(self) -> None:
        changes = self.env["studio.menu"]._changes()
        own = {row.id: row for row in self.own("sys.menu")}
        parents = {i: changes.get(i, {}).get("parent_id", row.parent_id.id or None)
                   for i, row in own.items()}  # fmt: skip
        done: set[int] = set()

        def new(menu_id: int) -> None:
            if menu_id in done:
                return
            done.add(menu_id)
            if parents[menu_id] in own:
                new(parents[menu_id])  # those above come first
            row = own[menu_id]
            try:
                now = {"name": row.name, "sequence": row.sequence, "parent_id": parents[menu_id],
                       "group_ids": row.group_ids.ids, "icon": row.icon or None,
                       **changes.get(menu_id, {})}  # fmt: skip
                values = self.menu(now)
                if row.action_id:
                    values["action_id"] = self.ref("sys.action", row.action_id.id)
                if not row.active:
                    values["active"] = False
            except Unnamed as why:
                self.leave(f"Menu {row.name}", why)
                return
            self.add("menus", Record(self.give(row, "menu", now["name"]), "sys.menu", values))

        for menu_id in own:
            new(menu_id)
        for menu_id, changed in changes.items():
            if menu_id in own:
                continue
            menu = self.env["sys.menu"].browse(menu_id)
            try:
                self.add("menus", Record(self.ref("sys.menu", menu_id).xml_id, "sys.menu",
                                         self.menu(changed)))  # fmt: skip
            except Unnamed as why:
                self.leave(f"Menu {menu.name}", why)

    def menu(self, changed: Mapping[str, Any]) -> dict[str, Any]:
        values = {name: changed[name] for name in ("name", "sequence", "icon")
                  if changed.get(name) is not None}  # fmt: skip
        if "parent_id" in changed:
            parent = changed["parent_id"]
            values["parent_id"] = self.ref("sys.menu", parent) if parent else None
        if "group_ids" in changed:
            values["group_ids"] = self.groups(changed["group_ids"])
        if changed.get("hidden"):
            values["active"] = False
        return values


def _placeholder(refs: list[Ref]) -> Callable[[Any], str]:
    """How :func:`~modora.addons.studio.operations.expression` writes values for a
    :class:`~modora.data.Format`: references as ``{0}``, kept in ``refs``."""

    def literal(value: Any) -> str:
        if isinstance(value, Ref):
            refs.append(value)
            return f"{{{len(refs) - 1}}}"
        if isinstance(value, list | tuple):
            return "[" + ", ".join(map(literal, value)) + "]"
        return ops.literal(value).replace("{", "{{").replace("}", "}}")

    return literal


# ---------------------------------------------------------------- files
_TITLES = {
    "fields": ("Custom fields", "custom fields"),
    "views": ("Changed screens", "views"),
    "scripts": ("Scripts", "scripts"),
    "actions": ("Actions", "actions"),
    "rules": ("Automation rules", "automation rules"),
    "menus": ("Menus", "menus"),
}


def export(
    env: Environment, name: str, *, title: str | None = None, scripts: bool = False
) -> Export:
    """The customizations of ``env``'s database as the addon ``name``; ``scripts`` too when
    asked."""
    if not _NAME.match(name) or keyword.iskeyword(name) or len(name) > 50:
        raise ValidationError(
            _(
                "Invalid module name {value!r}: use lowercase letters, digits and underscores.",
                value=name,
            )
        )
    if env["sys.module"].sudo().search_count([("name", "=", name), ("state", "=", "installed")]):
        raise ValidationError(
            _("A module named {value} is installed here. Choose another name.", value=name)
        )
    title = " ".join((title or name.replace("_", " ").capitalize()).split())
    found = _Collector(env, name, scripts)
    found.custom_fields()
    found.write_scripts()
    found.actions()
    found.offers()
    found.screens()  # after the actions that their buttons run
    found.rules()
    found.menus()
    if not found.records:
        raise UserError(_("There is nothing to export: nothing was customized in this database."))
    found.depends.discard(name)
    files = {f"data/{file}.py": _data_file(file, found.records[file])
             for file in _TITLES if file in found.records}  # fmt: skip
    counts = {file: len(found.records[file]) for file in _TITLES if file in found.records}
    manifest = {
        "name": title, "version": "0.1.0",
        "summary": "Screens, fields and rules made in the web client",
        "license": "LicenseRef-Proprietary", "modora": f">={_series()}",
        "depends": sorted(found.depends - {"base"}) or ["base"], "data": list(files),
    }  # fmt: skip
    files = {
        "__init__.py": f'"""{title.replace(chr(34), chr(39))}."""\n'.replace("\\", ""),
        "__manifest__.py": _source(manifest) + "\n",
        "pyproject.toml": _project(name),
        "README.md": _readme(name, title, counts, found.left_out),
        **files,
    }
    return Export(name, files, found.left_out, counts)


def _data_file(file: str, records: list[Record]) -> str:
    body = "".join(f"    {_source(record, 4)},\n" for record in records)
    names = [one for one in ("Command", "Format", "Record", "Ref") if f"{one}(" in body
             or f"{one}." in body]  # fmt: skip
    return (
        f'"""{_TITLES[file][0]}."""\n\nfrom modora.data import {", ".join(names)}\n\n'
        f"RECORDS = [\n{body}]\n"
    )


def _series() -> str:
    """``major.minor`` of this Modora: the oldest the exported module is for."""
    return ".".join(__version__.split(".")[:2])


def _project(name: str) -> str:
    return f"""\
[project]
name = "modora-{name.replace("_", "-")}"
version = "0.1.0"
readme = "README.md"
requires-python = ">=3.13"
dependencies = ["modora>={_series()}"]

[project.entry-points."modora.addons"]
{name} = "modora.addons.{name}"

[build-system]
requires = ["hatchling>=1.27"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
include = ["**"]
exclude = ["/pyproject.toml", "/README.md"]
dev-mode-dirs = [".."]

[tool.hatch.build.targets.wheel.sources]
"" = "modora/addons/{name}/"
"""


def _readme(name: str, title: str, counts: Mapping[str, int], left_out: list[str]) -> str:
    rows = "".join(f"| `data/{file}.py` | {count} {_TITLES[file][1]} |\n"
                   for file, count in counts.items())  # fmt: skip
    missing = "".join(f"- {line}\n" for line in left_out)
    missing = f"\n## Not in here\n\n{missing}" if missing else ""
    return f"""\
# {title}

Made with *Export customizations*. A normal Modora addon: put this folder into a folder of
addons and install it in another database.

```bash
modora module install {name} -d other --addons-path addons
```

| File | What |
|---|---|
{rows}{missing}"""


def write(result: Export, folder: Path) -> Path:
    """Write the addon into ``folder`` (created if needed); returns its own folder, which must
    not exist yet."""
    target = folder / result.name
    if target.exists():
        raise UserError(_("{target} exists already.", target=target))
    for name, text in result.files.items():
        path = target.joinpath(*PurePosixPath(name).parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    return target
