# SPDX-License-Identifier: Apache-2.0
"""Menus and window actions (stored by data files; the web client reads them)."""

from __future__ import annotations

import re
from typing import Any

from modora.exceptions import MissingError, ValidationError
from modora.orm import api, fields, models
from modora.tools.expr import ExpressionError, safe_eval

ACTION_TYPES = [
    ("window", "Window"),
    ("client", "Client screen"),
    ("url", "URL"),
    ("server", "Server"),
    ("report", "Report"),
]
REPORT_FORMATS = {"pdf": "application/pdf", "html": "text/html; charset=utf-8"}

#: First segments of ``/web/...`` addresses that are not client addresses (server routes, and
#: ``new``, which opens a new record).
RESERVED_PATHS = frozenset({"static", "content", "session", "database", "upload", "health", "new"})
_PATH = re.compile(r"[a-z][a-z0-9_-]*")
_ID_PATH = re.compile(r"action-([0-9]+)")


class SysAction(models.Model):
    _name = "sys.action"
    _description = "Action"
    _order = "name, id"

    name = fields.Char(required=True, translate=True)
    type = fields.Selection(ACTION_TYPES, default="window", required=True)
    res_model = fields.Char(string="Model", help="Model a window action opens.")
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
    method = fields.Char(help="Public model method called by a server action.")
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

    @api.constrains("type", "res_model", "url", "method", "report", "tag")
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
            if action.type == "server" and not action.method:
                raise ValidationError(f"Action {action.name}: a server action needs a method.")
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
        (``module.name``) or a path. A domain or context written as an expression is evaluated
        with ``active_id`` (the record the action is opened from, or ``None``) and ``uid``."""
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
        rows = self.search_read([], ["name", "parent_id", "action_id", "icon", "group_ids"])
        action_ids = {row["action_id"] for row in rows if row["action_id"]}
        paths = {
            row["id"]: row["path"]
            for row in self.env["sys.action"].browse(sorted(action_ids)).read(["path"])
        }
        children: dict[int | None, list[dict[str, Any]]] = {}
        for row in rows:
            if (
                groups is not None
                and row["group_ids"]
                and not groups.intersection(row["group_ids"])
            ):
                continue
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
