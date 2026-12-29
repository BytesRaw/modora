# SPDX-License-Identifier: Apache-2.0
"""Customized views: what the studio changed on each, version by version (ARCHITECTURE §6.6).

A ``studio.customization`` holds the operations (:mod:`modora.addons.studio.operations`) made
on one primary view, and keeps one ``sys.view`` extension, marked ``custom``, made from them.
Nothing else reads the operations: showing a view costs what it did before.

Each save is a ``studio.version``. Undo goes back to the version before the current one;
*Back to the original* is a version without operations.

**Refitting.** Whenever modules change (and when a custom field is deleted), every
customization is made again on the views the modules define now
(:meth:`StudioCustomization._refit`). An operation that no longer fits (its field is gone) is
left out and kept in ``broken``; the others stay. Administrators find it in their inbox. An
operation left out is tried again at the next change, so it returns with what it was about.
"""

from __future__ import annotations

import copy
import logging
from collections.abc import Iterable, Iterator, Mapping, Sequence
from typing import Any

from modora import _, _for, ui, view
from modora.addons.base.models.sys_automation import check_condition
from modora.addons.studio import operations as ops
from modora.addons.studio.actions import action_values, links, protected
from modora.addons.studio.places import lines_shown, screens
from modora.exceptions import AccessError, ConflictError, MissingError, UserError, ValidationError
from modora.orm import Environment, api, fields, models
from modora.report import registry_reports
from modora.tools.i18n import registry_catalog, translate_arch
from modora.ui import Node
from modora.views.expressions import compile_arch
from modora.views.inheritance import apply_changes, combine, with_custom_fields
from modora.views.validation import ViewError, validate

_logger = logging.getLogger(__name__)

GROUP = "studio.group_studio"
MAX_OPERATIONS = 1000


def check_studio(env: Environment) -> None:
    """Raise unless the user may customize screens."""
    if not env.su and not env.user.has_group(GROUP):
        raise AccessError(_("You are not allowed to customize screens."))


def _placed(arch: Node, place: str = "") -> Iterator[tuple[ops.Item, Node]]:
    """The nodes of a view with the items they are, those of the views in it included."""
    item: ops.Item = {"tag": arch.tag}
    if "name" in arch.attrs:
        item["name"] = arch.attrs["name"]
    if place:
        item["in"] = place
    yield item, arch
    holds = arch.tag in ("field", "tile")
    for child in arch.children:
        inside = place
        if holds:
            holder = f"tile:{item.get('name')}" if arch.tag == "tile" else str(item.get("name"))
            inside = f"{place}/{holder}/{child.tag}".lstrip("/")
        yield from _placed(child, inside)


def _find(arch: Node, item: ops.Item) -> Node | None:
    return next((node for found, node in _placed(arch) if found == item), None)


class _Maker:
    """Makes the operations of one view: what they put on it, and whether they fit."""

    def __init__(self, env: Environment, model: str, view_type: str) -> None:
        self.env = env(su=True)
        self.model = model
        self.view_type = view_type

    def changes(
        self, arch: Node, operation: dict[str, Any], actions: Mapping[str, str]
    ) -> Node:  # fmt: skip
        return ops.extension(
            [operation], arch, actions, lambda item, type_: self.own(arch, item, type_)
        )

    def make(
        self, arch: Node, operations: Iterable[dict[str, Any]], actions: Mapping[str, str]
    ) -> tuple[Node, Node]:
        """``arch`` (modified) with ``operations`` made one after the other, and the extension
        that does the same."""
        changes: list[Node] = []
        for operation in operations:
            made = self.changes(arch, operation, actions)
            changes += made.children
            arch = apply_changes(arch, made, ops.describe(operation))
        return arch, Node("inherit", {}, changes)

    def fit(
        self, arch: Node, operations: Iterable[dict[str, Any]]
    ) -> tuple[Node, list[dict[str, Any]], list[dict[str, Any]]]:
        """``arch`` with the ``operations`` that fit; those, and the others as
        ``{"operation", "change", "reason"}``."""
        fitting: list[dict[str, Any]] = []
        broken: list[dict[str, Any]] = []
        for operation in operations:
            what = ops.describe(operation)
            try:
                copy = Node.from_json(arch.to_json())
                changed = apply_changes(copy, self.changes(arch, operation, {}), what)
                validate(changed, self.env.registry[self.model], self.view_type, view=what)
                self.check(changed, operation)
            except (ViewError, ValidationError) as error:
                broken.append({"operation": operation, "change": what, "reason": str(error)})
            else:
                arch = changed
                fitting.append(operation)
        return arch, fitting, broken

    def check(self, arch: Node, operation: dict[str, Any]) -> None:
        """Check what the validation of views does not: the actions of buttons, the views that
        fields name and the records that tiles show. ``arch`` has ``operation`` made."""
        if operation["op"] not in ("add", "change"):
            return
        item = ops.item_of(operation)
        attrs = operation["node"]["attrs"] if operation["op"] == "add" else operation["set"]
        if item["tag"] in ops.BUTTONS and "does" in attrs:
            action_values(self.env, self.model_at(arch, item.get("in")), attrs)
        if item["tag"] in ("kpi", "tile") and attrs.get("domain"):
            node = _find(arch, item)
            shown = node.attrs.get("model") if node else None
            check_condition(self.env[shown or self.model], attrs["domain"])
        for type_, name in (attrs.get("views") or {}).items():
            comodel = self.comodel(arch, item)
            found = self.env.ref(name, raise_if_not_found=False)
            if (
                found is None or found._name != "sys.view"
                or (found.model, found.type, found.mode) != (comodel, type_, "primary")
            ):  # fmt: skip
                raise ValidationError(
                    _("there is no {type} view {value} of these lines", type=type_, value=name)
                )

    def model_at(self, arch: Node, place: str | None) -> str:
        """The model of the view at ``place`` (:mod:`~modora.addons.studio.operations`)."""
        model = self.model
        parts = (place or "").split("/")
        for index in range(0, len(parts) - 1, 2):
            holder = parts[index]
            if holder.startswith("tile:"):
                tile = _find(arch, {"tag": "tile", "name": holder[5:]})
                model = (tile.attrs.get("model") if tile else None) or model
                continue
            model = self._target(model, holder)
        return model

    def comodel(self, arch: Node, item: ops.Item) -> str:
        return self._target(self.model_at(arch, item.get("in")), item.get("name"))

    def _target(self, model: str, name: Any) -> str:
        field = self.env.registry[model]._fields.get(name)
        if field is None or field.type not in ("one2many", "many2many"):
            raise ValidationError(_("{model} has no lines {value!r}", model=model, value=name))
        return field.comodel_name  # type: ignore[attr-defined]

    def own(self, arch: Node, item: ops.Item, type_: str) -> Node | None:
        """The view that the field ``item`` shows its lines with, as the modules define it now;
        nothing when it holds one already."""
        node = _find(arch, item)
        if node is None:
            raise ValidationError(_("there is no {get} on the view any more", get=item.get("name")))
        if any(child.tag == type_ for child in node.children):
            return None
        views, comodel = self.env["sys.view"], self.comodel(arch, item)
        primary = views.browse()
        if name := (node.attrs.get("views") or {}).get(type_):
            found = self.env.ref(name, raise_if_not_found=False)
            if found is not None and found._name == "sys.view" and found.type == type_:
                primary = found
        customizations = self.env["studio.customization"]
        primary = primary or customizations._primary(comodel, type_)
        view = customizations._original(comodel, type_, primary)
        view.attrs = {key: value for key, value in view.attrs.items() if key != "parent"}
        return view


def _refuse_new(broken: list[dict[str, Any]], known: Iterable[dict[str, Any]]) -> None:
    """An error for the first of ``broken`` that is not among those ``known`` before."""
    before = [b["operation"] for b in known]
    for one in broken:
        if one["operation"] not in before:
            raise ValidationError(_("This change does not fit: {one}", one=one["reason"]))


class StudioCustomization(models.Model):
    _name = "studio.customization"
    _description = "Customized Screen"
    _order = "model, type, id"
    _rec_name = "title"

    view_id = fields.Many2one("sys.view", "View", required=True, ondelete="cascade", index=True)
    extension_id = fields.Many2one("sys.view", "Changes", ondelete="set null")
    generated = fields.Boolean(
        help="No module defines the view: it was made from the model's fields to change it."
    )
    model = fields.Char(related="view_id.model", store=True, index=True)
    type = fields.Selection(related="view_id.type", store=True)
    title = fields.Char(compute="_compute_title")
    operations = fields.Json()
    broken = fields.Json(help="The changes that no longer fit, with the reason of each.")
    state = fields.Selection(
        [("on", "In use"), ("partly", "Partly switched off"), ("none", "The original")],
        compute="_compute_state",
    )
    problems = fields.Text("Switched off", compute="_compute_state")
    change_count = fields.Integer("Changes", compute="_compute_state")
    version = fields.Integer(readonly=True)
    version_id = fields.Many2one("studio.version", "Version in use", ondelete="set null")
    version_ids = fields.One2many("studio.version", "customization_id", "Versions")

    _view_unique = models.UniqueIndex("view_id", message="A view has one customization.")

    @api.depends("view_id")
    def _compute_title(self) -> None:
        for row in self:
            cls = self.env.registry.models.get(row.model or "")
            row.title = f"{(cls and cls._description) or row.model}: {row.type}"

    @api.depends("operations", "broken")
    def _compute_state(self) -> None:
        for row in self:
            broken = row.broken or []
            row.change_count = len(row.operations or [])
            row.state = "partly" if broken else "on" if row.operations else "none"
            row.problems = "\n".join(f"{b['change']}: {b['reason']}" for b in broken) or False

    # ------------------------------------------------------------ for the client
    @api.private
    def _check_studio(self) -> None:
        check_studio(self.env)

    @api.model
    @api.private
    def _primary(self, model: str, view_type: str, view_id: int | None = None) -> Any:
        """The primary view the client shows (as superuser), empty when it is generated."""
        if model not in self.env.registry:
            raise MissingError(_("Unknown model {model}.", model=model))
        if view_type not in ops.ADDABLE:
            raise UserError(_("The studio does not change {view_type} views.", view_type=view_type))
        views = self.env["sys.view"].sudo()
        domain: list[Any] = [("model", "=", model), ("type", "=", view_type),
                             ("mode", "=", "primary")]  # fmt: skip
        if view_id:
            domain.append(("id", "=", view_id))
        found = views.search(domain, limit=1)
        if view_id and not found:
            raise MissingError(_("This view does not exist any more."))
        return found

    @api.model
    @api.private
    def _of(self, primary: Any) -> Any:
        return self.sudo().search([("view_id", "=", primary.id)]) if primary else self.sudo()

    @api.model
    @api.readonly
    @api.tool(listed=True)
    def load(self, model: str, view_type: str, view_id: int | None = None) -> dict[str, Any]:
        """What the editor needs about a view: what :meth:`preview` returns, and ``{"view_id",
        "version", "broken", "can_undo", "fields", "custom", "relations", "lines"}``: the changes that no
        longer fit, the fields of the model, whether it takes new ones, the models a new link
        may go to, and in ``lines`` the fields of forms that show their lines with this view."""
        self._check_studio()
        primary = self._primary(model, view_type, view_id)
        row = self._of(primary)
        records = self.env[model]
        custom = self.env["sys.custom_field"]
        return {
            **self._draft(model, view_type, primary, row.operations or []),
            "view_id": primary.id or None,
            "version": row.version or 0,
            "broken": row.broken or [],
            "can_undo": bool(row.version_id.previous_id),
            "fields": records.fields_get(),
            "custom": bool(getattr(type(records), "_custom_fields", False)),
            "relations": custom.fields_get(["relation"])["relation"]["selection"],
            "lines": lines_shown(self.env, model, view_type).get(primary.id or None, [])
            if view_type in ops.LINE_VIEWS else [],
        }  # fmt: skip

    @api.model
    @api.readonly
    @api.tool(listed=True)
    def preview(
        self, model: str, view_type: str, changes: Sequence[Any], version: int = 0,
        view_id: int | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        """The view with ``changes`` made after those in use, without keeping them:
        ``{"arch", "expressions", "operations"}``: the view as the client gets it, the
        conditions its nodes have as they are written (``{"field:email": {"invisible": …}}``),
        and all operations, merged."""
        self._check_studio()
        primary = self._primary(model, view_type, view_id)
        row = self._locked(primary, version)
        merged = self._merged(model, view_type, primary, row, changes)
        return self._draft(model, view_type, primary, merged, row.broken or [])

    @api.model
    @api.tool(confirm=True, listed=True)
    def apply(
        self, model: str, view_type: str, changes: Sequence[Any], version: int = 0,
        view_id: int | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        """Make ``changes`` (operations) on a view for everyone, after those already made;
        ``version`` is the one the editor started from. Returns what :meth:`load` does."""
        self._check_studio()
        if not changes:
            raise ValidationError(_("There is nothing to change."))
        primary = self._primary(model, view_type, view_id)
        row = self._locked(primary, version)
        merged = self._merged(model, view_type, primary, row, changes)
        if not primary:
            primary, row = self._generate(model, view_type)
        elif not row:
            row = self.sudo().create({"view_id": primary.id})
        row._set(merged)
        return self.load(model, view_type, primary.id)

    @api.private
    def _merged(
        self, model: str, view_type: str, primary: Any, row: Any, changes: Any
    ) -> list[dict[str, Any]]:  # fmt: skip
        """The operations of ``row`` and then ``changes`` (checked)."""
        if not isinstance(changes, list):
            raise ValidationError(_("Changes are a list of operations."))
        original = self._original(model, view_type, primary)
        shown = {ops.key_of(item) for item, _node in _placed(original)}
        before = row.operations or []
        merged = ops.merge(before, changes, view_type, shown)
        known = protected(before)
        if any(known.get(name) != made for name, made in protected(merged).items()):
            self._check_may_run()
        if len(merged) > MAX_OPERATIONS:
            raise UserError(_("This screen has too many changes. Go back to the original first."))
        return merged

    @api.private
    def _draft(
        self, model: str, view_type: str, primary: Any, operations: list[dict[str, Any]],
        known: Iterable[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        """``operations`` made on the view the modules define; with ``known`` (the changes
        that did not fit before) any other that does not fit is an error."""
        maker = _Maker(self.env, model, view_type)
        original = self._original(model, view_type, primary)
        try:
            arch, _changes = maker.make(original, operations, {})
            validate(arch, self.env.registry[model], view_type, view=f"{model} {view_type}")
            for operation in operations:
                maker.check(arch, operation)
        except (ViewError, ValidationError):
            original = self._original(model, view_type, primary)
            arch, _fitting, broken = maker.fit(original, operations)
            if known is not None:
                _refuse_new(broken, known)
        expressions: dict[str, dict[str, str]] = {}
        for item, node in _placed(arch):
            written = {k: v for k, v in node.attrs.items()
                       if k in ops.CONDITIONS and isinstance(v, str)}  # fmt: skip
            if written:
                expressions[ops.key_of(item)] = written
        catalog = registry_catalog(self.pool, self.env.context.get("lang") or "")
        return {"arch": translate_arch(compile_arch(arch), catalog), "expressions": expressions,
                "operations": operations}  # fmt: skip

    @api.private
    def _check_may_run(self) -> None:
        """Buttons that change records work with the rights of whoever presses them, or with
        every right: who may make actions on records makes them."""
        if not self.env.su and not self.env["sys.action"]._access_info("create")[0]:
            raise AccessError(_("Only those who may make actions add buttons that change records."))

    @api.model
    @api.readonly
    @api.tool(listed=True)
    def choices(self, model: str) -> dict[str, Any]:
        """What the buttons of ``model``'s screens may do and be for: ``{"groups", "actions",
        "reports", "methods", "models", "links", "may_run"}``. ``actions`` are those that exist
        (``[id, name, type]``), ``links`` the fields of other models that point at these
        records, ``may_run`` whether the user may make buttons that change records."""
        self._check_studio()
        if model not in self.env.registry:
            raise MissingError(_("Unknown model {model}.", model=model))
        cls = self.env.registry[model]
        groups = self.env["auth.group"].sudo().search([], order="name")
        actions = self.env["sys.action"].sudo().search_read(
            [("customization_id", "=", False),
             "|", ("type", "in", ["window", "url"]),
             "&", ("type", "in", ["server", "report"]), ("res_model", "=", model)],
            ["name", "type", "res_model"], order="name, id",
        )  # fmt: skip
        reports = registry_reports(self.env.registry)
        methods = sorted(
            name for name in dir(cls)
            if not name.startswith("_") and api.is_automatable(cls, name)
        )  # fmt: skip
        return {
            "groups": [[group.id, group.display_name] for group in groups],
            "actions": [[row["id"], row["name"], row["type"]] for row in actions],
            "reports": [[key, one.name] for key, one in sorted(reports.items())
                        if one.model == model],
            "methods": [[name, name.replace("action_", "").replace("_", " ").strip().capitalize()]
                        for name in methods],
            "models": self.env["studio.menu"]._openable(),
            "links": links(self.env, model),
            "may_run": self.env.su or self.env["sys.action"]._access_info("create")[0],
        }  # fmt: skip

    @api.model
    @api.readonly
    @api.tool(listed=True)
    def lines(self, model: str, views: Mapping[str, str] | None = None) -> dict[str, Any]:
        """What the editor needs about a field whose lines are records of ``model`` and that
        names ``views`` (external ids by type): ``{"fields", "custom", "views"}``. For each type
        in ``views``, the view that shows unless the field has one of its own: ``{"view_id",
        "lines", "screens", "choices"}``: where a change of it shows (the fields with lines, the
        actions) and the views to choose from (``[external id, name]``)."""
        self._check_studio()
        if model not in self.env.registry:
            raise MissingError(_("Unknown model {model}.", model=model))
        stored = self.env["sys.view"].sudo()
        names = {id_: name for name, id_ in stored._by_external_id().items()}
        ids = {name: id_ for id_, name in names.items()}
        found = {}
        for view_type in ops.LINE_VIEWS:
            primary = stored.search([("model", "=", model), ("type", "=", view_type),
                                     ("mode", "=", "primary")])  # fmt: skip
            default = primary[:1].id or None
            chosen = ids.get((views or {}).get(view_type, ""), default)
            view_id = chosen if chosen in primary.ids else default
            found[view_type] = {
                "view_id": view_id,
                "lines": lines_shown(self.env, model, view_type).get(view_id, []),
                "screens": screens(self.env, model, view_type) if view_id == default else [],
                "choices": [[names[one.id], one.name] for one in primary if one.id in names],
            }
        return {"fields": self.env[model].fields_get(), "views": found,
                "custom": bool(getattr(self.env.registry[model], "_custom_fields", False))}  # fmt: skip

    @api.model
    @api.tool(confirm=True, listed=True)
    def add_field(self, model: str, values: Mapping[str, Any]) -> dict[str, Any]:
        """Make a new field of ``model`` (a custom field, from ``string``, ``field_type``,
        ``selection``, ``relation`` and ``help``): ``{"name", "fields"}``. It is on no screen
        yet, but on those that show all custom fields."""
        self._check_studio()
        cls = self.env.registry.models.get(model)
        if cls is None or not getattr(cls, "_custom_fields", False):
            raise UserError(_("New fields cannot be added to these records."))
        unknown = set(values) - {"string", "field_type", "selection", "relation", "help"}
        if unknown or not str(values.get("string") or "").strip():
            raise ValidationError(_("A new field needs a label."))
        custom = self.env["sys.custom_field"].sudo()
        base = custom._name_for(str(values["string"]))
        name, number = base, 1
        while name in cls._fields:  # another field with this label
            number += 1
            name = f"{base[:58]}_{number}"
        custom.create({**values, "model": model, "name": name})
        return {"name": name, "fields": self.env[model].fields_get()}

    @api.model
    @api.tool(confirm=True, listed=True)
    def undo(
        self, model: str, view_type: str, version: int, view_id: int | None = None
    ) -> dict[str, Any]:  # fmt: skip
        """Go back to the version before the current one."""
        self._check_studio()
        primary = self._primary(model, view_type, view_id)
        row = self._locked(primary, version)
        previous = row.version_id.previous_id
        if not previous:
            raise UserError(_("There is nothing to undo."))
        known = protected(row.operations or [])
        if any(known.get(name) != made
               for name, made in protected(previous.operations or []).items()):  # fmt: skip
            self._check_may_run()  # it would bring back a button that changes records
        row._use(previous)
        return self.load(model, view_type, primary.id)

    @api.model
    @api.tool(confirm=True, listed=True)
    def reset(
        self, model: str, view_type: str, version: int, view_id: int | None = None
    ) -> dict[str, Any]:  # fmt: skip
        """Show the view as the modules define it again (a version of its own: undo brings
        the changes back)."""
        self._check_studio()
        primary = self._primary(model, view_type, view_id)
        row = self._locked(primary, version)
        if row.operations or row.broken:
            row._set([])
        return self.load(model, view_type, primary.id)

    @api.model
    @api.tool(confirm=True, listed=True)
    def forget_broken(
        self, model: str, view_type: str, version: int, view_id: int | None = None
    ) -> dict[str, Any]:  # fmt: skip
        """Drop the changes that no longer fit, so they do not return with what they were
        about."""
        self._check_studio()
        primary = self._primary(model, view_type, view_id)
        row = self._locked(primary, version)
        if row.broken:
            gone = [b["operation"] for b in row.broken]
            row._set([o for o in row.operations or [] if o not in gone])
        return self.load(model, view_type, primary.id)

    @api.private
    def _locked(self, primary: Any, version: int) -> Any:
        """The customization of ``primary``, if it still is at ``version``."""
        row = self._of(primary)
        if (row.version or 0) != version:
            raise ConflictError(
                _("Somebody else changed this screen meanwhile. Reload it to go on from there.")
            )
        return row

    @api.model
    @api.private
    def _generate(self, model: str, view_type: str) -> tuple[Any, Any]:
        """Store the view made from the model's fields, to have something to change."""
        arch = self.env[model].sudo()._default_arch(view_type)
        primary = self.env["sys.view"].sudo().create({
            "name": f"studio.{model}.{view_type}", "model": model, "type": view_type,
            "arch": arch,
        })  # fmt: skip
        return primary, self.sudo().create({"view_id": primary.id, "generated": True})

    @api.model
    @api.private
    def _new_dashboard(self, model: str) -> Any:
        """A dashboard about ``model`` for a menu of its own: it starts with one number. Never
        the one that shows where the model's own dashboard is asked for."""
        primary = self.env["sys.view"].sudo().create({
            "name": f"studio.{model}.dashboard", "model": model, "type": "dashboard",
            "priority": 100, "arch": self.env[model].sudo()._default_arch("dashboard"),
        })  # fmt: skip
        self.sudo().create({"view_id": primary.id, "generated": True})
        return primary

    # ------------------------------------------------------------ versions
    @api.private
    def _set(self, operations: list[dict[str, Any]]) -> None:
        """Make ``operations`` those of a new version; every one must fit, but for those
        already switched off."""
        self.ensure_one()
        _refuse_new(self._fit(operations)[1], self.broken or [])
        versions = self.version_ids
        made = self.env["studio.version"].sudo().create({
            "customization_id": self.id, "number": max(versions.mapped("number"), default=0) + 1,
            "previous_id": self._first_version().id if not self.version_id else self.version_id.id,
            "operations": operations,
        })  # fmt: skip
        self._use(made)

    @api.private
    def _first_version(self) -> Any:
        """Version 0, without changes: what the first undo goes back to."""
        return self.env["studio.version"].sudo().create(
            {"customization_id": self.id, "number": 0, "operations": []}
        )  # fmt: skip

    @api.private
    def _use(self, version: Any) -> None:
        self.write({"version_id": version.id, "version": version.number,
                    "operations": version.operations or []})  # fmt: skip
        self._refit()
        # the pages of everyone show it at once
        self.env["sys.bus"].sudo()._send_many(
            [("broadcast", "views/changed", {"model": self.model})]
        )

    # ------------------------------------------------------------ fitting
    @api.model
    @api.private
    def _original(self, model: str, view_type: str, primary: Any, custom: bool = True) -> Node:
        """The view as the modules define it; ``custom``: with the custom fields it shows by
        itself."""
        if not primary:
            return Node.from_json(copy.deepcopy(self.env[model].sudo()._default_arch(view_type)))
        cls = self.env.registry[primary.model]
        rows = {i: r for i, r in primary._rows(primary.model).items() if not r.custom}
        arch = combine(rows, primary.id, cls)
        return with_custom_fields(arch, cls) if custom else arch

    @api.private
    def _fit(
        self, operations: Iterable[dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """The ``operations`` that fit the view as the modules define it now, one after the
        other, and the others as ``{"operation", "change", "reason"}``."""
        primary = self.view_id
        original = self._original(primary.model, primary.type, primary)
        maker = _Maker(self.env, primary.model, primary.type)
        return maker.fit(original, operations)[1:]

    @api.private
    def _maker(self) -> _Maker:
        """What makes the operations of this customization."""
        return _Maker(self.env, self.model, self.type)

    @api.private
    def _extension(self, operations: list[dict[str, Any]]) -> dict[str, Any]:
        """The extension that makes ``operations`` (which fit), and the actions of their
        buttons."""
        primary = self.view_id
        actions = self.env["sys.action"]._of_buttons(self, ops.buttons(operations))
        original = self._original(primary.model, primary.type, primary)
        return self._maker().make(original, operations, actions)[1].to_json()

    @api.private
    def _refit(self) -> Any:
        """Make the extensions of these customizations again from the operations that fit the
        views as they are now; returns the customizations with newly broken operations."""
        worse = self.browse()
        for row in self:
            if row.generated:  # it follows the fields of the model
                arch = self.env[row.model].sudo()._default_arch(row.type)
                if row.view_id.arch != arch:
                    row.view_id.arch = arch
            fitting, broken = row._fit(row.operations or [])
            known = [b["operation"] for b in row.broken or []]
            if any(b["operation"] not in known for b in broken):
                worse |= row
            if (row.broken or []) != broken:
                row.broken = broken
            values = {"arch": row._extension(fitting), "active": bool(fitting)}
            if row.extension_id:
                row.extension_id.write(values)
            elif fitting:
                row.extension_id = row.view_id.create({
                    **values, "name": f"studio.changes.{row.view_id.name}", "custom": True,
                    "model": row.view_id.model, "type": row.view_id.type, "mode": "extension",
                    "inherit_id": row.view_id.id,
                })  # fmt: skip
        return worse

    @api.private
    def _tell_administrators(self) -> None:
        """An inbox item per customization that lost changes, for every administrator."""
        admins = self.env.ref("base.group_admin").sudo()
        users = self.env["auth.user"].sudo().search([("group_ids", "in", admins.ids)])
        self.env["mail.inbox"]._notify(
            {"user_id": user.id, "kind": "message", "res_model": row._name, "res_id": row.id,
             "record_name": row.title,
             "summary": _for(
                 user.lang, "Some changes to a screen no longer fit and are off: {title}",
                 title=row.title)}
            for row in self for user in users
        )  # fmt: skip

    # ------------------------------------------------------------ views
    @view(id="customization_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("title", string="Screen"), ui.field("model"), ui.field("state", widget="badge"),
            ui.field("change_count"), ui.field("version"), ui.field("write_uid", string="By"),
            ui.field("write_date", string="Date"), create=False, delete=False,
        )  # fmt: skip

    @view(id="customization_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("action_original", string="Back to the original",
                                invisible="state == 'none'",
                                confirm="Show this screen as its module defines it?")),
            ui.sheet(
                ui.group(
                    ui.group(ui.field("model"), ui.field("type"), ui.field("state"), name="main"),
                    ui.group(ui.field("version"), ui.field("change_count"), name="numbers"),
                ),
                ui.group(ui.field("problems"), invisible="state != 'partly'", name="problems"),
                ui.notebook(ui.page("Versions", ui.field("version_ids", ui.list(
                    ui.field("number"), ui.field("change_count"),
                    ui.field("create_uid", string="By"), ui.field("create_date", string="Date"),
                ), nolabel=True, readonly=True), name="versions")),
            ), create=False, edit=False, delete=False,
        )  # fmt: skip

    def action_original(self) -> bool:
        """Show these screens as their modules define them (undo in the studio brings the
        changes back)."""
        self._check_studio()
        for row in self.sudo():
            if row.operations or row.broken:
                row._set([])
        return True


class StudioVersion(models.Model):
    _name = "studio.version"
    _description = "Version of a Customized Screen"
    _order = "number desc, id desc"
    _rec_name = "number"

    customization_id = fields.Many2one("studio.customization", required=True, ondelete="cascade",
                                       index=True)  # fmt: skip
    number = fields.Integer("Version", required=True)
    previous_id = fields.Many2one("studio.version", ondelete="set null")
    operations = fields.Json()
    change_count = fields.Integer("Changes", compute="_compute_change_count")

    @api.depends("operations")
    def _compute_change_count(self) -> None:
        for version in self:
            version.change_count = len(version.operations or [])


class SysViewStudio(models.Model):
    _inherit = "sys.view"

    @api.private
    def _check_models(self, model_names: Iterable[str], modules: Iterable[str] = ()) -> None:
        customizations = self.env["studio.customization"].sudo().search([])
        worse = customizations.browse()
        for row in customizations:
            try:
                if row._refit():
                    worse |= row
            except ViewError:  # the modules' own view is broken: told below
                _logger.debug("view %s cannot be combined", row.view_id.name)
        if worse:
            worse._tell_administrators()
        parent: Any = super()
        parent._check_models(model_names, modules)


class AuthUserStudio(models.Model):
    _inherit = "auth.user"

    def _session_values(self) -> dict[str, Any]:
        parent: Any = super()
        return {**parent._session_values(), "studio": self.has_group(GROUP)}


class SysCustomFieldStudio(models.Model):
    _inherit = "sys.custom_field"

    def unlink(self) -> bool:
        result = super().unlink()
        self.env["sys.view"].sudo()._check_models(())  # screens it was put on
        return result
