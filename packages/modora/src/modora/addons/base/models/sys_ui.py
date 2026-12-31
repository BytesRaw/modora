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
from collections.abc import Iterable
from typing import Any
from urllib.parse import quote

from modora import _, ui, view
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
MAX_COUNTERS = 100
_logger = logging.getLogger(__name__)
REPORT_FORMATS = {"pdf": "application/pdf", "html": "text/html; charset=utf-8"}

#: First segments of ``/web/...`` addresses that are not client addresses (server routes, and
#: ``new``, which opens a new record). The client's service worker leaves them to the server.
RESERVED_PATHS = frozenset({
    "client", "content", "database", "export", "health", "hooks", "new", "personal-data", "ready",
    "session", "static", "translations", "upload",
})  # fmt: skip
_PATH = re.compile(r"[a-z][a-z0-9_-]*")
_ID_PATH = re.compile(r"action-([0-9]+)")
_PLACEHOLDER = re.compile(r"\{([a-z_][a-z0-9_]*)\}")  # a value of the record, in a URL action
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
    view_id = fields.Many2one(
        "sys.view", "View", ondelete="set null",
        help="The view of the action's first type, for models with several (empty: the first).",
    )  # fmt: skip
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
        help='Records the action is for: a domain, e.g. [["state", "=", "draft"]]. For one that '
        "opens records or an address, those of the model it is opened from."
    )
    from_model = fields.Selection(_models, string="Opened from", help="The model of the record a "
                                  "window or URL action is opened from (active_id).")  # fmt: skip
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

    active = fields.Boolean(
        default=True, help="Off while the module it belongs to is switched off."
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
                    _(
                        "Action {action}: the path {path!r} must start with a lowercase letter and hold only lowercase letters, digits, - and _; it cannot be action-<number> or one of {RESERVED_PATHS}.",
                        action=action.name,
                        path=path,
                        RESERVED_PATHS=", ".join(sorted(RESERVED_PATHS)),
                    )
                )

    @api.constrains("view_id", "view_mode", "res_model")
    def _check_view(self) -> None:
        for action in self:
            shown = action.view_id
            first = (action.view_mode or "").split(",")[0].strip()
            if shown and (shown.model, shown.type, shown.mode) != (
                action.res_model, first, "primary"
            ):  # fmt: skip
                raise ValidationError(
                    _(
                        "Action {action}: {shown} is no {first} view of its records.",
                        action=action.name,
                        shown=shown.name,
                        first=first,
                    )
                )

    @api.constrains("type", "res_model", "url", "method", "report", "tag", "step_ids",
                    "condition", "from_model")  # fmt: skip
    def _check_type(self) -> None:
        for action in self:
            if action.type in ("window", "server", "report") and not action.res_model:
                raise ValidationError(
                    _(
                        "Action {action}: a {type} action needs a model.",
                        action=action.name,
                        type=action.type,
                    )
                )
            if action.type == "url" and not action.url:
                raise ValidationError(
                    _("Action {action}: a URL action needs a URL.", action=action.name)
                )
            if action.type == "client" and not action.tag:
                raise ValidationError(
                    _("Action {action}: a client action needs a tag.", action=action.name)
                )
            if action.type == "server" and not action.method and not action.step_ids:
                raise ValidationError(
                    _(
                        "Action {action}: a server action needs a step or a method.",
                        action=action.name,
                    )
                )
            about = action._about()
            if about and about in self.env.registry:
                check_condition(self.env[about], action.condition)
                for name in _PLACEHOLDER.findall(action.url or "") if action.from_model else ():
                    if name not in self.env[about]._fields:
                        raise ValidationError(
                            _(
                                "Action {action}: there is no field {value}.",
                                action=action.name,
                                value=name,
                            )
                        )
            if action.type == "report" and not action.report:
                raise ValidationError(
                    _("Action {action}: a report action needs a report.", action=action.name)
                )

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
                            _(
                                "Action {action}: its {value} is not a valid expression: {error}",
                                action=action.name,
                                value=name,
                                error=error,
                            )
                        ) from None
                if value not in (None, False) and not isinstance(value, kind):
                    raise ValidationError(
                        _(
                            "Action {action}: its {value} must be a {list}.",
                            action=action.name,
                            value=name,
                            list="list" if kind is list else "mapping",
                        )
                    )

    @api.readonly
    def load_action(self, ref: int | str, active_id: int | None = None) -> dict[str, Any]:
        """The action ``ref`` as the web client opens it: an id, ``action-<id>``, an external id
        (``module.name``), a path, or ``model-<model name>`` for the records of any model the
        user may read (Settings opens those without a menu). A domain or context written as an
        expression is evaluated with ``active_id`` (the record the action is opened from, or
        ``None``) and ``uid``.

        An action with groups is for their members only, and one with a ``condition`` for the
        records that meet it. ``{field}`` in the address of a URL action with ``from_model``
        stands for a value of the record."""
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
                action = found.exists()
        elif isinstance(ref, str) and ref:
            action = self.search([("path", "=", ref)], limit=1)
        if not action or not action.sudo().active:
            raise MissingError(_("Action {ref} not found.", ref=ref))
        fields_ = ["name", "type", "res_model", "view_mode", "domain", "context", "target",
                   "url", "method", "help", "path", "report", "tag", "view_id"]  # fmt: skip
        values = action.read(fields_)[0]
        about = action._about() if values["type"] != "server" else None
        if about and about in self.env.registry and (action.condition or action.from_model):
            values["url"] = action._for_record(self.env[about], active_id, values["url"])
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
    def _about(self) -> str | None:
        """The model whose records the action's condition is about."""
        return self.from_model if self.type in ("window", "url") else self.res_model

    @api.private
    def _for_record(self, model: Any, res_id: Any, url: str | None) -> str | None:
        """Raise unless this action is for the record ``res_id`` of ``model``; returns ``url``
        with the record's values in it."""
        record = model.with_context(active_test=False).browse(
            [res_id] if isinstance(res_id, int) else []
        )
        if self.condition and not (
            record and record.search_count([("id", "=", record.id), *as_domain(self.condition)])
        ):
            raise UserError(_("{value} is not for this record.", value=self.name))
        names = list(dict.fromkeys(_PLACEHOLDER.findall(url or "")))
        if not names:
            return url
        if not record:
            raise UserError(_("{value} is opened from a record.", value=self.name))
        row = record.read(names)[0]
        for name in names:
            field = model._fields[name]
            if field.type == "many2one" and row[name]:
                row[name] = record[name].display_name
        return _PLACEHOLDER.sub(
            lambda found: quote(str(row[found[1]] if row[found[1]] is not None else ""), safe=""),
            url or "",
        )

    @api.private
    def _offered_refs(self, refs: Iterable[str]) -> dict[str, dict[str, Any]]:
        """The actions that buttons name (``refs``: external ids and ``action-<id>``) by those
        names, without the ones that are gone, not offered to the user, or opening records of a
        model the user may not read."""
        ids = {ref: int(found[1]) for ref in refs if (found := _ID_PATH.fullmatch(ref))}
        names = {tuple(ref.split(".", 1)): ref for ref in refs if ref not in ids}
        if names:
            rows = self.env["sys.external_id"].sudo().search_read(
                [("model", "=", self._name), ("module", "in", sorted({m for m, _n in names})),
                 ("name", "in", sorted({n for _m, n in names}))], ["module", "name", "res_id"],
            )  # fmt: skip
            for row in rows:
                if ref := names.get((row["module"], row["name"])):
                    ids[ref] = row["res_id"]
        found = {row["id"]: row for row in self.search_read(
            [("id", "in", sorted(set(ids.values())))], ["type", "res_model", "confirm", "domain", "context"]
        )} if ids else {}  # fmt: skip
        result = {}
        for ref, id_ in ids.items():
            action = found.get(id_)
            if action is None:
                continue
            opens = action["res_model"] if action["type"] == "window" else None
            if opens and (
                opens not in self.env.registry or not self.env[opens]._access_info("read")[0]
            ):
                continue
            result[ref] = action
        return result

    @api.readonly
    def count_related(self, refs: list[str], active_id: int) -> dict[str, int]:
        """How many records each of the window actions ``refs`` (as buttons name them) lists when
        it is opened from the record ``active_id``: the numbers of a form's counters, with one
        query for each model whose records they open. An action that the user is not offered is
        left out."""
        if not isinstance(refs, list) or not all(isinstance(ref, str) for ref in refs):
            raise ValidationError(_("Give the names of the actions to count for."))
        offered = {ref: row for ref, row in self._offered_refs(refs[:MAX_COUNTERS]).items()
                   if row["type"] == "window"}  # fmt: skip
        names = {"active_id": active_id, "uid": self.env.uid}
        asked: dict[tuple[str, bool], list[tuple[str, Any]]] = {}
        for ref, offer in offered.items():
            domain, context = (
                safe_eval(value, names) if isinstance(value, str) else value
                for value in (offer["domain"], offer["context"])
            )
            active = bool((context or {}).get("active_test", True))
            asked.setdefault((offer["res_model"], active), []).append((ref, domain))
        counts: dict[str, int] = {}
        for (model, active), pairs in asked.items():
            records = self.env[model].with_context(active_test=active)
            numbers = records._count_each([domain for _ref, domain in pairs])
            counts.update(zip([ref for ref, _domain in pairs], numbers, strict=True))
        return counts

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
            raise MissingError(_("This action does not exist any more."))
        if not self._offered():
            raise AccessError(
                _("You are not allowed to run {definition}.", definition=definition.name)
            )
        if definition.res_model not in self.env.registry:
            raise MissingError(_("Unknown model {res_model}.", res_model=definition.res_model))
        if not isinstance(ids, list) or not all(type(i) is int for i in ids):
            raise ValidationError(_("Give the ids of the records to run the action on."))
        started = time.monotonic()
        model = self.env[definition.res_model].with_context(active_test=False)
        wanted = [("id", "in", list(dict.fromkeys(ids))), *as_domain(definition.condition)]
        records = model.search(wanted, order="id").with_env(self.env)
        skipped = len(set(ids)) - len(records)
        if not records:
            raise UserError(
                _("{definition} is not for the selected records.", definition=definition.name)
            )
        if definition.run_as == "system":
            records = records.sudo()
        state, error, shown, opened = "done", "", "", None
        with collect_output() as lines:
            try:
                with self.env.cr.savepoint():
                    if definition.method:
                        if not api.is_public_method(type(records), definition.method):
                            raise UserError(
                                _(
                                    "{records} has no method {method}.",
                                    records=records._name,
                                    method=definition.method,
                                )
                            )
                        result = getattr(records, definition.method)()
                        opened = result if isinstance(result, dict) and "type" in result else None
                    notes = definition.step_ids._run_on(records)
            except Exception as exc:
                if is_retryable(exc):
                    raise
                state, error, opened = "failed", f"{type(exc).__name__}: {exc}", None
                shown = str(exc) if isinstance(exc, UserError) else (
                    _("{name} failed. An administrator finds why in Settings, Automation, Runs.",
                      name=definition.name)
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
            raise MissingError(_("Unknown model {value}.", value=name))
        self.env[name].check_access("read")
        return {"id": 0, "name": cls._description or name, "type": "window", "res_model": name,
                "view_mode": "list,form", "domain": None, "context": {}, "target": "current",
                "url": None, "method": None, "help": None, "path": f"model-{name}",
                "report": None, "tag": None, "view_id": None}  # fmt: skip

    @api.private
    def _open_record(self, model: str, res_id: int) -> dict[str, Any]:
        """The action opening one record in its form."""
        if model not in self.env.registry or not self.env[model].browse(res_id).exists():
            raise MissingError(_("This record does not exist any more."))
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
            [("type", "=", "report"), ("res_model", "=", model), ("in_form", "=", True)],
            ["name", "report"],
        )

    @api.private
    def _report_definition(self) -> Any:
        from modora.report import registry_reports

        self.ensure_one()
        definition = registry_reports(self.env.registry).get(self.report or "")
        if self.type != "report" or definition is None:
            raise MissingError(_("Report {report} not found.", report=self.report or self.name))
        return definition

    @api.private
    def _render_report(self, ids: list[int], format: str = "pdf") -> tuple[bytes, str, str]:
        """Render the report of this action for records ``ids`` as the current user;
        returns ``(content, filename, mimetype)``."""
        if format not in REPORT_FORMATS:
            raise ValidationError(
                _("Unknown report format {format!r} (pdf or html).", format=format)
            )
        definition = self._report_definition()
        docs = self.env[definition.model].browse(ids).exists()
        if not docs:
            raise MissingError(_("Nothing to print."))
        docs.check_access("read")
        content = definition.render(docs, format)
        return content, definition.filename_for(docs, format), REPORT_FORMATS[format]

    @api.private
    def _by_report(self, report: str) -> Any:
        """The report action printing ``report`` (an external id)."""
        action = self.sudo().search(
            [("type", "=", "report"), ("report", "=", report)], order="in_form desc, id", limit=1
        )
        if not action:
            raise MissingError(_("Report {report} not found.", report=report))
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
                ui.group(ui.field("from_model", invisible="type not in ('window', 'url')"),
                         ui.field("condition", string="Only for records",
                                  invisible="type != 'server' and not from_model",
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
                    raise ValidationError(
                        _("Menu {menu} cannot be its own parent.", menu=menu.name)
                    )
                seen.add(parent.id)
                parent = parent.parent_id
