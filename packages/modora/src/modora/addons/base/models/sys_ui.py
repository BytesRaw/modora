# SPDX-License-Identifier: Apache-2.0
"""Menus and actions (stored by data files; the web client reads them).

A **window** action opens the records of a model. A **server** action is *an action on
records*: typed steps (``sys.automation_action``, those of automation rules), or a public
method, that the *Actions* menu of a model's lists and forms offers to the users of its groups.
:meth:`SysAction.run` runs it once on the whole selection in a savepoint, with the user's
rights unless ``run_as`` says otherwise, and logs it in ``sys.automation_run``.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any

from modora import ui, view
from modora.addons.base.models.sys_automation import as_domain, check_condition
from modora.addons.base.models.sys_script import collect_output
from modora.db.errors import is_retryable
from modora.exceptions import AccessError, MissingError, UserError, ValidationError
from modora.orm import api, fields, models
from modora.tools.expr import ExpressionError, safe_eval

ACTION_TYPES = [
    ("window", "Window"),
    ("client", "Client screen"),
    ("url", "URL"),
    ("server", "Server"),
    ("report", "Report"),
]
_logger = logging.getLogger(__name__)
REPORT_FORMATS = {"pdf": "application/pdf", "html": "text/html; charset=utf-8"}

#: First segments of ``/web/...`` addresses that are not client addresses (server routes, and
#: ``new``, which opens a new record). The client's service worker leaves them to the server.
RESERVED_PATHS = frozenset({
    "client", "content", "database", "export", "health", "hooks", "new", "personal-data", "ready",
    "session", "static", "upload",
})  # fmt: skip
_PATH = re.compile(r"[a-z][a-z0-9_-]*")
_ID_PATH = re.compile(r"action-([0-9]+)")
_MODEL_PATH = re.compile(r"model-([a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+)")


def _models(model: Any) -> list[tuple[str, str]]:
    """The models with records an action can open or run on."""
    return sorted(
        ((name, cls._description or name) for name, cls in model.env.registry.models.items()
         if not cls._abstract),
        key=lambda pair: pair[1].lower(),
    )  # fmt: skip


class SysAction(models.Model):
    _name = "sys.action"
    _description = "Action"
    _order = "name, id"

    name = fields.Char(required=True, translate=True)
    type = fields.Selection(ACTION_TYPES, default="window", required=True)
    res_model = fields.Selection(_models, string="Model", help="The model whose records a window "
                                 "action opens, a server action changes or a report prints.")  # fmt: skip
    view_mode = fields.Char(default="list,form", help="View types, comma-separated.")
    domain = fields.Json(
        help="Domain applied to the records shown: a list, or an expression text that may use "
        "active_id (the record the action was opened from) and uid."
    )
    context = fields.Json(
        help="Context given to the views: an object, or an expression text like the domain's."
    )
    target = fields.Selection(
        [("current", "Main area"), ("main", "Main area, new trail"), ("new", "Dialog")],
        default="current",
        required=True,
        help="Main area, new trail: the action replaces the breadcrumbs instead of adding a step.",
    )
    url = fields.Char(help="Address opened by a URL action.")
    method = fields.Char(help="Public model method called by a server action (instead of, or "
                              "before, its steps).")  # fmt: skip
    step_ids = fields.One2many("sys.automation_action", "action_id", string="Steps", copy=True)
    condition = fields.Json(
        help='Records a server action is for: a domain, e.g. [["state", "=", "draft"]].'
    )
    in_list = fields.Boolean("In lists", default=True,
                             help="Offered for the records selected in a list.")  # fmt: skip
    in_form = fields.Boolean("In forms", default=True)
    group_ids = fields.Many2many(
        "auth.group", string="Groups", help="Who sees and runs the action (empty: every user)."
    )
    run_as = fields.Selection(
        [("user", "The user running it"), ("system", "The system: every right")],
        default="user", required=True, string="Rights",
        help="With the system's rights, users change through the action what they may only read.",
    )  # fmt: skip
    confirm = fields.Char("Question first", help="Asked before the action runs.")
    run_ids = fields.One2many("sys.automation_run", "action_id", string="Runs")
    tag = fields.Char(help="The screen of the web client a client action opens (an addon's own "
                           "screen, registered as registry.screens).")  # fmt: skip
    help = fields.Html(help="Shown when the action has no records.")
    report = fields.Char(
        help="External id of the report a report action prints (modora.report definitions)."
    )
    path = fields.Char(
        help="Name of the action in web client addresses, e.g. contacts for /web/contacts "
        "(without one, addresses use action-<id>)."
    )

    _path_unique = models.UniqueIndex("path", message="Another action already has this path.")

    @api.constrains("path")
    def _check_path(self) -> None:
        for action in self:
            path = action.path
            if not path:
                continue
            if not _PATH.fullmatch(path) or path in RESERVED_PATHS or _ID_PATH.fullmatch(path):
                raise ValidationError(
                    f"Action {action.name}: the path {path!r} must start with a lowercase letter "
                    "and hold only lowercase letters, digits, - and _; it cannot be "
                    f"action-<number> or one of {', '.join(sorted(RESERVED_PATHS))}."
                )

    @api.constrains("type", "res_model", "url", "method", "report", "tag", "step_ids",
                    "condition")  # fmt: skip
    def _check_type(self) -> None:
        for action in self:
            if action.type in ("window", "server", "report") and not action.res_model:
                raise ValidationError(
                    f"Action {action.name}: a {action.type} action needs a model."
                )
            if action.type == "url" and not action.url:
                raise ValidationError(f"Action {action.name}: a URL action needs a URL.")
            if action.type == "client" and not action.tag:
                raise ValidationError(f"Action {action.name}: a client action needs a tag.")
            if action.type == "server":
                if not action.method and not action.step_ids:
                    raise ValidationError(
                        f"Action {action.name}: a server action needs a step or a method."
                    )
                if action.res_model in self.env.registry:
                    check_condition(self.env[action.res_model], action.condition)
            if action.type == "report" and not action.report:
                raise ValidationError(f"Action {action.name}: a report action needs a report.")

    @api.constrains("domain", "context")
    def _check_expressions(self) -> None:
        for action in self:
            for name, kind in (("domain", list), ("context", dict)):
                value = action[name]
                if isinstance(value, str):
                    try:
                        value = safe_eval(value, {"active_id": 0, "uid": 0})
                    except ExpressionError as error:
                        raise ValidationError(
                            f"Action {action.name}: its {name} is not a valid expression: {error}"
                        ) from None
                if value not in (None, False) and not isinstance(value, kind):
                    raise ValidationError(
                        f"Action {action.name}: its {name} must be a "
                        f"{'list' if kind is list else 'mapping'}."
                    )

    @api.readonly
    def load_action(self, ref: int | str, active_id: int | None = None) -> dict[str, Any]:
        """The action ``ref`` as the web client opens it: an id, ``action-<id>``, an external id
        (``module.name``), a path, or ``model-<model name>`` for the records of any model the
        user may read (Settings opens those without a menu). A domain or context written as an
        expression is evaluated with ``active_id`` (the record the action is opened from, or
        ``None``) and ``uid``."""
        if isinstance(ref, str) and (by_model := _MODEL_PATH.fullmatch(ref)):
            return self._model_action(by_model.group(1))
        action = self.browse()
        if isinstance(ref, int) or (isinstance(ref, str) and ref.isdigit()):
            action = self.browse(int(ref)).exists()
        elif isinstance(ref, str) and (by_id := _ID_PATH.fullmatch(ref)):
            action = self.browse(int(by_id.group(1))).exists()
        elif isinstance(ref, str) and "." in ref:
            found = self.env.ref(ref, raise_if_not_found=False)
            if found is not None and found._name == self._name:
                action = found
        elif isinstance(ref, str) and ref:
            action = self.search([("path", "=", ref)], limit=1)
        if not action:
            raise MissingError(f"Action {ref} not found.")
        fields_ = ["name", "type", "res_model", "view_mode", "domain", "context", "target",
                   "url", "method", "help", "path", "report", "tag"]  # fmt: skip
        values = action.read(fields_)[0]
        if "activity" in (values["view_mode"] or "") and not hasattr(
            self.env.registry.models.get(values["res_model"]), "activity_board"
        ):  # set by an addon since uninstalled
            kept = [v for v in values["view_mode"].split(",") if v.strip() != "activity"]
            values["view_mode"] = ",".join(kept)
        names = {"active_id": active_id if isinstance(active_id, int) else None,
                 "uid": self.env.uid}  # fmt: skip
        for name in ("domain", "context"):
            if isinstance(values[name], str):
                values[name] = safe_eval(values[name], names)
        return values

    # ------------------------------------------------------------ actions on records
    @api.private
    def _for_records(self, model: str) -> Any:
        """The server actions of ``model`` the user may run (as superuser)."""
        found = self.sudo().search_fetch(
            [("type", "=", "server"), ("res_model", "=", model)],
            ["name", "confirm", "in_list", "in_form", "condition"],
        )  # fmt: skip
        return found.filtered(lambda action: action.with_env(self.env)._offered())

    @api.private
    def _offered(self) -> bool:
        """Whether the user is in one of the action's groups, when it has some."""
        groups = self.sudo().group_ids.ids
        return (
            self.env.su or not groups
            or not self.env.user.sudo()._effective_group_ids().isdisjoint(groups)
        )  # fmt: skip

    @api.readonly
    def matching_actions(self, model: str, res_id: int) -> list[int]:
        """The ids of the server actions of ``model`` that are for the record ``res_id``: the
        user may run them and the record meets their condition."""
        record = self.env[model].with_context(active_test=False).browse(res_id)
        return [
            action.id for action in self._for_records(model)
            if not action.condition
            or record.search_count([("id", "=", res_id), *as_domain(action.condition)])
        ]  # fmt: skip

    def run(self, ids: list[int]) -> dict[str, Any]:
        """Run this server action on the records ``ids`` of its model, all at once: ``{"state",
        "count", "skipped", "error", "action"}``. Records the user may not read or that do not
        meet its condition are ``skipped``. A failure undoes the whole run and is logged with
        it, so it comes back as ``state: "failed"`` with the ``error`` to show; ``action`` is
        what a called method wants opened."""
        self.ensure_one()
        definition = self.sudo().exists()
        if not definition or definition.type != "server":
            raise MissingError("This action does not exist any more.")
        if not self._offered():
            raise AccessError(f"You are not allowed to run {definition.name}.")
        if definition.res_model not in self.env.registry:
            raise MissingError(f"Unknown model {definition.res_model}.")
        if not isinstance(ids, list) or not all(type(i) is int for i in ids):
            raise ValidationError("Give the ids of the records to run the action on.")
        started = time.monotonic()
        model = self.env[definition.res_model].with_context(active_test=False)
        wanted = [("id", "in", list(dict.fromkeys(ids))), *as_domain(definition.condition)]
        records = model.search(wanted, order="id").with_env(self.env)
        skipped = len(set(ids)) - len(records)
        if not records:
            raise UserError(f"{definition.name} is not for the selected records.")
        if definition.run_as == "system":
            records = records.sudo()
        state, error, shown, opened = "done", "", "", None
        with collect_output() as lines:
            try:
                with self.env.cr.savepoint():
                    if definition.method:
                        if not api.is_public_method(type(records), definition.method):
                            raise UserError(f"{records._name} has no method {definition.method}.")
                        result = getattr(records, definition.method)()
                        opened = result if isinstance(result, dict) and "type" in result else None
                    notes = definition.step_ids._run_on(records)
            except Exception as exc:
                if is_retryable(exc):
                    raise
                state, error, opened = "failed", f"{type(exc).__name__}: {exc}", None
                shown = str(exc) if isinstance(exc, UserError) else (
                    f"{definition.name} failed. An administrator finds why in Settings, "
                    "Automation, Runs."
                )  # fmt: skip
                if not isinstance(exc, UserError):
                    _logger.exception("action %s (%s) failed", definition.name, definition.id)
            else:
                if notes:
                    state, error = "partial", "\n".join(notes)
                    shown = error
        self.env["sys.automation_run"].sudo().create({
            "action_id": definition.id, "user_id": self.env.uid, "state": state,
            "record_count": len(records), "error": error or False,
            "output": "\n".join(lines) or False, "duration_ms": int((time.monotonic() - started) * 1000),
        })  # fmt: skip
        return {"state": state, "count": len(records), "skipped": skipped,
                "error": shown or None, "action": opened}  # fmt: skip

    @api.private
    def _model_action(self, name: str) -> dict[str, Any]:
        """A window action on every record of the model ``name``, stored nowhere."""
        cls = self.env.registry.models.get(name)
        if cls is None or cls._abstract:
            raise MissingError(f"Unknown model {name}.")
        self.env[name].check_access("read")
        return {"id": 0, "name": cls._description or name, "type": "window", "res_model": name,
                "view_mode": "list,form", "domain": None, "context": {}, "target": "current",
                "url": None, "method": None, "help": None, "path": f"model-{name}",
                "report": None, "tag": None}  # fmt: skip

    @api.private
    def _open_record(self, model: str, res_id: int) -> dict[str, Any]:
        """The action opening one record in its form."""
        if model not in self.env.registry or not self.env[model].browse(res_id).exists():
            raise MissingError("This record does not exist any more.")
        main = self._main_action(model)
        return {**self.load_action(main.id if main else f"model-{model}"), "res_id": res_id}

    @api.private
    def _main_action(self, model: str) -> Any:
        """The window action that opens the model's records in the web client (as superuser):
        the first with a form to open one in, so not a dashboard; empty when there is none."""
        found = self.sudo().search([("type", "=", "window"), ("res_model", "=", model)], order="id")
        opens = found.filtered(lambda action: "form" in (action.view_mode or "").split(","))
        return (opens or found)[:1]

    @api.private
    def _record_paths(self, model: str, res_ids: list[int]) -> dict[int, str]:
        """Web client addresses of records (``/web/<action>/<id>``), through the model's first
        window action; empty when the model has none."""
        action = self._main_action(model)
        if not action:
            return {}
        ref = action.path or f"action-{action.id}"
        return {res_id: f"/web/{ref}/{res_id}" for res_id in res_ids}

    @api.readonly
    def load_reports(self, model: str) -> list[dict[str, Any]]:
        """The report actions printing ``model`` (the form's Print menu)."""
        return self.search_read(
            [("type", "=", "report"), ("res_model", "=", model)], ["name", "report"]
        )

    @api.private
    def _report_definition(self) -> Any:
        from modora.report import registry_reports

        self.ensure_one()
        definition = registry_reports(self.env.registry).get(self.report or "")
        if self.type != "report" or definition is None:
            raise MissingError(f"Report {self.report or self.name} not found.")
        return definition

    @api.private
    def _render_report(self, ids: list[int], format: str = "pdf") -> tuple[bytes, str, str]:
        """Render the report of this action for records ``ids`` as the current user;
        returns ``(content, filename, mimetype)``."""
        if format not in REPORT_FORMATS:
            raise ValidationError(f"Unknown report format {format!r} (pdf or html).")
        definition = self._report_definition()
        docs = self.env[definition.model].browse(ids).exists()
        if not docs:
            raise MissingError("Nothing to print.")
        docs.check_access("read")
        content = definition.render(docs, format)
        return content, definition.filename_for(docs, format), REPORT_FORMATS[format]

    @api.private
    def _by_report(self, report: str) -> Any:
        """The report action printing ``report`` (an external id)."""
        action = self.sudo().search([("type", "=", "report"), ("report", "=", report)], limit=1)
        if not action:
            raise MissingError(f"Report {report} not found.")
        return action.with_env(self.env)

    # ------------------------------------------------------------ views
    @view(id="action_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("name"), ui.field("type"), ui.field("res_model"),
            ui.field("group_ids", widget="many2many_tags"), ui.field("path", optional="hide"),
        )  # fmt: skip

    @view(id="action_form", type="form")
    def _view_form(self) -> Any:
        window, server = "type != 'window'", "type != 'server'"
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("name"), ui.field("type"),
                             ui.field("res_model", invisible="type in ('url', 'client')",
                                      required="type in ('window', 'server', 'report')"),
                             ui.field("path", invisible="type == 'server'"),
                             ui.field("confirm", invisible=server,
                                      placeholder="Close these deals?"),
                             ui.field("run_as", invisible=server), name="main"),
                    ui.group(
                        ui.field("view_mode", invisible=window),
                        ui.field("target", invisible=window),
                        ui.field("domain", invisible=window),
                        ui.field("context", invisible=window),
                        ui.field("url", invisible="type != 'url'"),
                        ui.field("tag", invisible="type != 'client'"),
                        ui.field("report", invisible="type != 'report'"),
                        ui.field("in_list", invisible=server),
                        ui.field("in_form", invisible=server),
                        ui.field("group_ids", widget="many2many_tags",
                                 placeholder="Every user"),
                        name="settings",
                    ),
                ),
                ui.group(ui.field("condition", string="Only for records", invisible=server,
                                  placeholder='[["state", "=", "draft"]]'),
                         ui.field("help", invisible=window), name="details"),
                ui.notebook(
                    ui.page("Steps", ui.field("step_ids", ui.list(
                        ui.field("sequence", widget="handle"), ui.field("kind"),
                        ui.field("values", invisible="kind != 'set_values'"),
                        ui.field("method", invisible="kind != 'call_method'"),
                        ui.field("webhook_id", invisible="kind != 'webhook'"),
                        ui.field("script_id", invisible="kind != 'script'"),
                        editable="bottom",
                    ), nolabel=True), name="steps"),
                    ui.page("Runs", ui.field("run_ids", ui.list(
                        ui.field("create_date", string="Date"), ui.field("user_id"),
                        ui.field("state", widget="badge"), ui.field("record_count"),
                        ui.field("duration_ms"), ui.field("error"), ui.field("output"),
                    ), readonly=True, nolabel=True), name="runs"),
                    ui.page("Method", ui.group(ui.field("method"), name="method"),
                            name="method"),
                    name="server", invisible=server,
                ),
            )
        )  # fmt: skip

    @view(id="action_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name"), ui.field("res_model"), ui.field("path"),
            ui.group_by("type"), ui.group_by("res_model"),
        )  # fmt: skip


class SysMenu(models.Model):
    _name = "sys.menu"
    _description = "Menu"
    _order = "sequence, id"

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    parent_id = fields.Many2one("sys.menu", ondelete="cascade", index=True)
    child_ids = fields.One2many("sys.menu", "parent_id", string="Submenus")
    action_id = fields.Many2one("sys.action", ondelete="set null")
    group_ids = fields.Many2many("auth.group", help="Groups that see the menu (empty: every user).")
    icon = fields.Char(
        help="Icon of a root menu (an app): an SVG file in an addon's static folder, as "
        "<addon>/<path> (contact/icons/app.svg is contact/static/icons/app.svg), drawn in one "
        "colour on the app's tile; or a short text such as a letter."
    )
    active = fields.Boolean(default=True)

    @api.readonly
    def load_menus(self) -> list[dict[str, Any]]:
        """The tree of active menus the user may see (a menu with groups is shown to their
        members; a menu without an action shows when it has visible submenus)."""
        groups = None if self.env.su else self.env.user.sudo()._effective_group_ids()
        rows = self._menu_rows()
        action_ids = {row["action_id"] for row in rows if row["action_id"]}
        paths = {
            row["id"]: row["path"]
            for row in self.env["sys.action"].search_read(
                [("id", "in", sorted(action_ids))], ["path"]
            )
        }
        children: dict[int | None, list[dict[str, Any]]] = {}
        for row in rows:
            if (
                groups is not None
                and row["group_ids"]
                and not groups.intersection(row["group_ids"])
            ):
                continue
            if row["action_id"] and row["action_id"] not in paths:
                row["action_id"] = None  # an action for other groups
            node = {"id": row["id"], "name": row["name"], "icon": row["icon"],
                    "action_id": row["action_id"], "action_path": paths.get(row["action_id"]),
                    "children": []}  # fmt: skip
            children.setdefault(row["parent_id"], []).append(node)

        def build(parent: int | None) -> list[dict[str, Any]]:
            result = []
            for node in children.get(parent, []):
                node["children"] = build(node["id"])
                if node["action_id"] or node["children"]:
                    result.append(node)
            return result

        return build(None)

    @api.private
    def _menu_rows(self) -> list[dict[str, Any]]:
        """The active menus in order, as ``load_menus`` arranges them (a hook)."""
        return self.search_read(
            [], ["name", "sequence", "parent_id", "action_id", "icon", "group_ids"]
        )

    @api.constrains("parent_id")
    def _check_parent(self) -> None:
        for menu in self:
            seen = {menu.id}
            parent = menu.parent_id
            while parent:
                if parent.id in seen:
                    raise ValidationError(f"Menu {menu.name} cannot be its own parent.")
                seen.add(parent.id)
                parent = parent.parent_id
