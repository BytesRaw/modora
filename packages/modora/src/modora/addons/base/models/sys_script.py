# SPDX-License-Identifier: Apache-2.0
"""Scripts: Python that administrators write in the client (PLAN P18.4).

For what the typed steps of actions and automation rules cannot do. A script runs as a step
(``sys.automation_action`` of the kind ``script``) or as a scheduled action
(``sys.cron.script_id``), on the records it is given and with their environment's rights.

**Whoever writes a script can do what the server can**, so:

* nothing runs and nothing can be saved unless the server's configuration has
  ``allow_scripts = true`` (:attr:`Registry.allow_scripts`), which no database can change;
* only members of ``base.group_script`` write scripts, in the client, shortly after signing in
  (:func:`~modora.addons.base.models.sys_session.require_confirmation`). :meth:`SysScript
  ._check_author` looks at the *request*: it must be the script's own form that calls. So an
  API key, an import, an automation rule, an action running as the system, a job, Ora or
  another script cannot write one, whatever rights they run with;
* every version is kept, and the audit log says who wrote it.

The checks of :mod:`modora.tools.scripts` (no imports, no private names) catch mistakes; they
are no sandbox. A run is one savepoint with a time limit. :meth:`SysScript.try_code` runs code
on chosen records, tells what it would change, and rolls the whole request back.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import CodeType
from typing import Any

import sqlalchemy as sa

from modora import _, ui, view
from modora.addons.base.models.sys_event import _models
from modora.addons.base.models.sys_session import require_confirmation
from modora.db.errors import is_retryable
from modora.exceptions import AccessError, UserError, ValidationError
from modora.modules.data_loader import loading_module
from modora.orm import api, fields, models
from modora.tools import scripts

_logger = logging.getLogger(__name__)

GROUP = "base.group_script"
MAX_SECONDS = 600
MAX_LINES = 500
MAX_LINE = 2000
MAX_SHOWN = 100
"""Changed records :meth:`SysScript.try_code` lists; the others are only counted."""

_PLUMBING = frozenset({"sys.event", "sys.bus", "sys.audit"})
"""Models a change writes by itself: not told when a script is tried."""

_output: ContextVar[list[str] | None] = ContextVar("modora_script_output", default=None)
_versioning: ContextVar[bool] = ContextVar("modora_script_versioning", default=False)

EXAMPLE = """\
# records: the selected records
for record in records:
    log(record.display_name)
"""


class ScriptError(Exception):
    """A script failed; the message says at which line. Users see it only as "failed", the run
    log and the author see the message."""


def _log_line(*parts: Any) -> None:
    lines = _output.get()
    if lines is not None and len(lines) < MAX_LINES:
        lines.append(" ".join(str(part) for part in parts)[:MAX_LINE])


NAMES: dict[str, Any] = {
    "log": _log_line,
    "print": _log_line,
    "UserError": UserError,
    "date": date,
    "datetime": datetime,
    "timedelta": timedelta,
    "Decimal": Decimal,
    "now": fields.Datetime.now,
    "today": fields.Date.today,
}
"""What a script gets besides ``env``, ``records`` and :data:`modora.tools.scripts.BUILTINS`."""

_KNOWN = {**NAMES, "env": None, "records": None}


def _own(env: Any) -> dict[str, Any]:
    """The names that depend on who runs the script: ``today()`` is their day."""
    return {"env": env, "today": lambda: fields.Date.today(env)}


@contextmanager
def collect_output() -> Iterator[list[str]]:
    """Collect what scripts :func:`log` meanwhile (for the line in the run log)."""
    lines: list[str] = []
    token = _output.set(lines)
    try:
        yield lines
    finally:
        _output.reset(token)


class SysScript(models.Model):
    _name = "sys.script"
    _description = "Script"
    _order = "name, id"
    _job_methods = frozenset({"_run_scheduled"})  # jobs may name private methods: not here

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    model = fields.Selection(
        _models, index=True, help="The records it is for; without one it only suits a schedule."
    )
    note = fields.Text("What it does")
    code = fields.Text(required=True, default=EXAMPLE, copy=False)
    time_limit = fields.Integer(
        "Time limit (s)", default=10, required=True, help="A run is stopped after this long."
    )
    version = fields.Integer(readonly=True, default=0, copy=False)
    version_ids = fields.One2many("sys.script_version", "script_id", "Versions", readonly=True)
    allowed = fields.Boolean(
        "Allowed by the server", compute="_compute_allowed",
        help="Whether the server's configuration has allow_scripts = true.",
    )  # fmt: skip

    def _compute_allowed(self) -> None:
        for script in self:
            script.allowed = self.env.registry.allow_scripts

    @api.constrains("time_limit")
    def _check_time_limit(self) -> None:
        for script in self:
            if not 1 <= script.time_limit <= MAX_SECONDS:
                raise ValidationError(
                    _(
                        "The time limit is between 1 and {MAX_SECONDS} seconds.",
                        MAX_SECONDS=MAX_SECONDS,
                    )
                )

    # ------------------------------------------------------------ writing
    @api.private
    def _check_author(self, *methods: str, model: str = "sys.script") -> None:
        """Raise unless the request being served is a member of the scripts group calling one
        of ``methods`` in the web client, shortly after signing in (see the module)."""
        from modora.http import request

        if loading_module():
            return  # the data files of an addon being installed: it brings Python code anyway
        user = self.env.user
        author = self.env.su or user.has_group(GROUP)
        refused = AccessError(
            _(
                'You are not allowed to write scripts: only members of the group "Write scripts" are.'
            )
        )
        if not author and not user.has_group("base.group_admin"):
            raise refused
        if not self.env.registry.allow_scripts:
            raise AccessError(
                _("Scripts are off on this server: its configuration needs allow_scripts = true.")
            )
        path = request.path if request else ""
        if self.env.su or path not in {f"/rpc/{model}/{method}" for method in methods}:
            raise AccessError(_("Scripts are written in their own form of the web client only."))
        if not author:
            raise refused
        require_confirmation(self.env, "Sign in again to save or try a script.")

    @api.private
    def _check_code(self, code: Any) -> None:
        problems = scripts.check(code if isinstance(code, str) else "", _KNOWN)
        if problems:
            raise ValidationError("\n".join(problems[:10]))

    def create(self, vals_list: Any) -> Any:
        rows = [vals_list] if isinstance(vals_list, dict) else list(vals_list)
        for vals in rows:
            self._check_code(vals.get("code", EXAMPLE))
        self._check_author("save", "create")
        rows = [{**vals, "version": 1} for vals in rows]
        found = super().create(rows)
        found._add_versions("wrote")
        return found

    def write(self, vals: Any) -> bool:
        if "code" in vals:
            self._check_code(vals["code"])
        self._check_author("save", "write")
        if "version" in vals or "version_ids" in vals:
            raise AccessError(_("Changing versions is not allowed: the server keeps them."))
        return self._store(vals, "changed")

    @api.private
    def _store(self, vals: dict[str, Any], verb: str) -> bool:
        """Write ``vals`` (checked); a new code is a new version."""
        changed = self.filtered(lambda s: "code" in vals and s.code != vals["code"])
        plain: Any = super(SysScript, self - changed)
        plain.write(vals)
        for script in changed:  # each has a number of its own
            plain = super(SysScript, script)
            plain.write({**vals, "version": script.version + 1})
        changed._add_versions(verb)
        others = self - changed
        others._audit_versions(f"{verb} the settings of")
        return True

    @api.private
    def _add_versions(self, verb: str) -> None:
        token = _versioning.set(True)
        try:
            self.env["sys.script_version"].sudo().create(
                [{"script_id": s.id, "number": s.version, "code": s.code} for s in self]
            )
        finally:
            _versioning.reset(token)
        self._audit_versions(verb)

    @api.private
    def _audit_versions(self, verb: str) -> None:
        login = self.env.user.login
        self.env["sys.audit"]._log_many(
            {"event": "script", "model": self._name, "res_id": script.id,
             "description": f"{login} {verb} script {script.name!r}, version {script.version}"}
            for script in self
        )  # fmt: skip

    def unlink(self) -> bool:
        if not self:
            return True
        raise AccessError(
            _(
                "Deleting scripts is not allowed: they are kept with their versions. "
                "Archive the script instead."
            )
        )

    # ------------------------------------------------------------ running
    @api.private
    def _run_on(self, records: Any) -> None:
        """Run the script on ``records`` with the rights of their environment, in the caller's
        savepoint; raises :class:`ScriptError` or the script's own :class:`UserError`."""
        self.ensure_one()
        script = self.sudo()
        if not script.active:
            raise UserError(_("The script {script} is archived.", script=script.name))
        if script.model and script.model != records._name:
            raise UserError(_("The script {script} is for other records.", script=script.name))
        self._execute(self._compiled(script), records, script.time_limit)

    @api.private
    def _compiled(self, script: Any) -> CodeType:
        """The code object of a stored script, compiled once per process and version."""
        cache = self.env.registry.cache.setdefault("scripts.compiled", {})
        source = script.code or ""
        found = cache.get(script.id)
        if found is None or found[0] != source:
            found = cache[script.id] = (source, scripts.compile_script(source))
        return found[1]

    @api.private
    def _execute(self, code: CodeType, records: Any, seconds: int) -> None:
        """Run ``code``: the only place a script runs."""
        env = records.env
        if not env.registry.allow_scripts:
            raise UserError(_("Scripts are switched off on this server."))
        started = time.monotonic()
        postgres = env.cr.dialect == "postgresql"
        try:
            if postgres:  # a slow query is stopped by the database
                self._limit_statements(seconds * 1000)
            scripts.run(code, {**NAMES, **_own(env), "records": records}, seconds)
            env.flush_all()
            if postgres:  # a failure rolls the setting back with the savepoint
                self._limit_statements(0)
        except scripts.ScriptTimeout as exc:
            line = scripts.error_line(exc.__traceback__)
            raise ScriptError(f"Line {line}: stopped after {seconds} seconds.") from None
        except UserError:
            raise
        except Exception as exc:
            if is_retryable(exc):
                raise
            line = scripts.error_line(exc.__traceback__)
            if time.monotonic() - started >= seconds:
                raise ScriptError(f"Line {line}: stopped after {seconds} seconds.") from exc
            raise ScriptError(f"Line {line}: {type(exc).__name__}: {exc}") from exc

    @api.private
    def _limit_statements(self, milliseconds: int) -> None:
        setting = sa.func.set_config("statement_timeout", str(milliseconds), True)
        self.env.cr.execute(sa.select(setting))

    @api.private
    def _run_scheduled(self, script_id: int) -> bool:
        """The run of a scheduled action: on no records, as the scheduled action's user. It is
        logged like a rule's run, and a failure does not fail the job."""
        script = self.sudo().browse(script_id).exists()
        if not script:
            return False
        started = time.monotonic()
        state, error = "done", ""
        with collect_output() as lines:
            try:
                with self.env.cr.savepoint():
                    script._run_on(self.env[script.model or self._name].browse())
            except Exception as exc:
                if is_retryable(exc):
                    raise
                state, error = "failed", f"{type(exc).__name__}: {exc}"
                _logger.warning("script %s (%s) failed: %s", script.name, script.id, exc)
        self.env["sys.automation_run"].sudo().create({
            "script_id": script.id, "user_id": self.env.uid, "state": state, "record_count": 0,
            "error": error or False, "output": "\n".join(lines) or False,
            "duration_ms": int((time.monotonic() - started) * 1000),
        })  # fmt: skip
        return state == "done"

    # ------------------------------------------------------------ trying
    @api.model
    def try_code(
        self, code: str, model: str | None = None, ids: list[int] | None = None,
        time_limit: int = 10, as_system: bool = False,
    ) -> dict[str, Any]:  # fmt: skip
        """Run ``code`` on the records ``ids`` of ``model``, tell what it did, and undo all of
        it (the request's transaction is rolled back: nothing is stored, sent or queued).

        Returns ``{"state", "error", "output", "changes", "counts"}``: ``changes`` lists up to
        :data:`MAX_SHOWN` records as ``{"kind", "model", "label", "id", "name", "fields"}``
        with each changed field's ``old`` and ``new`` text, ``counts`` all of them as
        ``[{"kind", "label", "count"}]``."""
        self._check_code(code)
        self._check_author("try_code")
        if model and model not in self.env.registry:
            raise ValidationError(_("Unknown model {model}.", model=model))
        if not 1 <= time_limit <= MAX_SECONDS:
            raise ValidationError(
                _("The time limit is between 1 and {MAX_SECONDS} seconds.", MAX_SECONDS=MAX_SECONDS)
            )
        env = self.env(su=True) if as_system else self.env
        records = env[model or self._name].with_context(active_test=False)
        records = records.search([("id", "in", list(ids or []))], order="id").with_env(env)
        state, error = "done", None
        transaction = self.env.transaction
        cr = self.env.cr
        trace: list[Any] = []
        changes: list[dict[str, Any]] = []
        counts: list[dict[str, Any]] = []
        try:
            with collect_output() as lines:
                try:
                    transaction.trace = trace
                    self._execute(scripts.compile_script(code), records, time_limit)
                    transaction.trace = None
                    changes, counts = self._traced(trace)
                except (UserError, ScriptError) as exc:
                    state, error = "failed", str(exc)
        finally:
            transaction.trace = None
            cr.rollback()
        for change in changes:  # what was there before, read after undoing it
            self._add_old_values(change)
        changes = [c for c in changes if c["kind"] != "write" or c["fields"]]
        login = self.env.user.login
        self.env["sys.audit"]._log("script", f"{login} tried a script on {len(records)} records",
                                   model=model or None, values={"code": code})  # fmt: skip
        return {"state": state, "error": error, "output": lines, "counts": counts,
                "changes": changes}  # fmt: skip

    @api.private
    def _traced(self, trace: list[Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """The records of a transaction's ``trace``, with their values as they are now."""
        kinds: dict[tuple[str, int], str] = {}
        for kind, model, ids in trace:
            if model in _PLUMBING:
                continue
            if model == "sys.job":  # the job that passes events on, queued with any change
                ids = self.env[model].sudo().browse(ids).filtered(
                    lambda job: job.model != "sys.event"
                ).ids  # fmt: skip
            for id_ in ids:
                before = kinds.get((model, id_))
                if kind == "unlink" and before == "create":
                    del kinds[model, id_]
                elif kind == "unlink" or before is None:
                    kinds[model, id_] = kind
        counted: dict[tuple[str, str], list[int]] = {}
        for (model, id_), kind in kinds.items():
            counted.setdefault((kind, model), []).append(id_)
        env = self.env(su=True)
        changes: list[dict[str, Any]] = []
        for (kind, model), ids in counted.items():
            shown = ids[: MAX_SHOWN - len(changes)]
            label = env[model]._description or model
            values = {} if kind == "unlink" else self._texts(model, shown)
            for id_ in shown:
                now = values.get(id_, {})
                changes.append({"kind": kind, "model": model, "label": label, "id": id_,
                                "name": now.pop("", None), "fields": now})  # fmt: skip
        counts = [{"kind": kind, "label": env[model]._description or model, "count": len(ids)}
                  for (kind, model), ids in counted.items()]  # fmt: skip
        return changes, counts

    @api.private
    def _add_old_values(self, change: dict[str, Any]) -> None:
        now = change["fields"]
        old = {}
        if change["kind"] != "create":
            old = self._texts(change["model"], [change["id"]]).get(change["id"], {})
            change["name"] = old.pop("", None) or change["name"]
        labels = self.env[change["model"]]._fields
        names = list(now) if change["kind"] != "unlink" else []
        change["fields"] = [
            {"name": name, "label": labels[name].string or name, "old": old.get(name, ""),
             "new": now[name]}
            for name in names if now[name] != old.get(name, "")
        ]  # fmt: skip

    @api.private
    def _texts(self, model: str, ids: list[int]) -> dict[int, dict[str, str]]:
        """The stored values of records as short texts, by id and field; ``""`` holds the
        record's name."""
        records = self.env(su=True)[model].with_context(active_test=False).browse(ids).exists()
        magic = {"id", "create_uid", "create_date", "write_uid", "write_date"}
        found: dict[int, dict[str, str]] = {}
        names = [
            name for name, field in records._fields.items()
            if name not in magic and field.saved and not getattr(field, "private", False)
            and field.type not in ("binary", "one2many")
        ]  # fmt: skip
        for record in records:
            values = found[record.id] = {"": record.display_name or ""}
            for name in names:
                values[name] = _text(records._fields[name], record[name])
        return found

    # ------------------------------------------------------------ views
    @view(id="script_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("name"), ui.field("model"), ui.field("version"), ui.field("write_uid"),
            ui.field("write_date"), delete=False,
        )  # fmt: skip

    @view(id="script_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("name"), ui.field("model"), ui.field("allowed"), name="main"),
                    ui.group(ui.field("time_limit"), ui.field("version"), ui.field("active"),
                             name="limits"),
                ),
                ui.group(ui.field("note"), name="note"),
                ui.notebook(
                    ui.page("Code", ui.field("code", widget="script", nolabel=True), name="code"),
                    ui.page("Versions", ui.field("version_ids", ui.list(
                        ui.field("number"), ui.field("create_uid", string="By"),
                        ui.field("create_date", string="Date"),
                    ), widget="script_versions", nolabel=True, readonly=True), name="versions"),
                ),
            ), delete=False,
        )  # fmt: skip

    @view(id="script_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name"), ui.field("model"), ui.field("code"),
            ui.filter("archived", "Archived", domain=[("active", "=", False)]),
            ui.group_by("model"),
        )  # fmt: skip


def _text(field: Any, value: Any) -> str:
    """``value`` as a short text a person can compare."""
    if isinstance(value, models.BaseModel):
        text = ", ".join(record.display_name or "" for record in value)
    elif field.type == "boolean":
        text = "Yes" if value else "No"
    elif value is None or value is False:
        text = ""
    elif isinstance(value, datetime):
        text = value.isoformat(" ", "seconds")
    else:
        text = str(value)
    return text if len(text) <= 200 else text[:199] + "…"


class SysScriptVersion(models.Model):
    """The code of a script as it once was. Written with the script and never changed."""

    _name = "sys.script_version"
    _description = "Script Version"
    _order = "script_id, number desc"
    _rec_name = "number"
    _job_methods = frozenset()

    script_id = fields.Many2one("sys.script", required=True, ondelete="restrict", index=True)
    number = fields.Integer("Version", required=True)
    code = fields.Text(required=True)

    _number_unique = models.UniqueIndex("script_id", "number")

    def create(self, vals_list: Any) -> Any:
        if not _versioning.get():
            raise AccessError(_("Changing versions is not allowed: the server keeps them."))
        return super().create(vals_list)

    def write(self, vals: Any) -> bool:
        raise AccessError(_("A version never changes."))

    def unlink(self) -> bool:
        if not self:
            return True
        raise AccessError(_("Deleting versions is not allowed: every one is kept."))

    def action_restore(self) -> dict[str, Any]:
        """Make this version's code the script's again (as a new version); opens the script."""
        self.ensure_one()
        self.check_access("read")
        script = self.script_id
        script._check_code(self.code)
        script._check_author("action_restore", model=self._name)
        script._store({"code": self.code}, f"restored version {self.number} of")
        return self.env["sys.action"]._open_record("sys.script", script.id)

    @view(id="script_version_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("action_restore", string="Restore this version")),
            ui.sheet(
                ui.group(ui.group(ui.field("script_id"), ui.field("number")),
                         ui.group(ui.field("create_uid", string="By"),
                                  ui.field("create_date", string="Date"))),
                ui.field("code", widget="script", nolabel=True),
            ), create=False, edit=False, delete=False,
        )  # fmt: skip
