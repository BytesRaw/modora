# SPDX-License-Identifier: Apache-2.0
"""Automation rules without code (PLAN P11.12).

A ``sys.automation_rule`` has a **trigger**, a **condition** and **actions**, all data:

* triggers: model events of the outbox (records created, changed (optionally only some
  fields), deleted, or a custom event; :mod:`modora.orm.events`), a time relative to a date
  field (checked by a scheduled action every five minutes), or an inbound webhook
  (``POST /web/hooks/<token>`` with ``{"ids": [...]}``, signed like ``sys.webhook.inbound``);
* the condition is a domain the records must match when the rule runs;
* ``sys.automation_action`` rows run in order on all matching records at once: set values,
  call a method marked ``@api.automatable``, send them to a webhook, run a script (the ``mail``
  addon adds posting a message, planning an activity, starting a cadence and sending an email
  template).

Nothing is evaluated as Python but scripts (``sys.script``), which the server's configuration
must allow. Rules run on the job queue in batches of ``batch_size``
records, as the superuser, each batch in a savepoint, and log every run in
``sys.automation_run``. **Loop guard:** the context of a run carries the chain of rules
running (:data:`modora.orm.events.CHAIN`); events caused by a run carry it too, and a rule
never runs again on an event its own chain caused, nor deeper than :data:`MAX_DEPTH` rules.
"""

from __future__ import annotations

import itertools
import secrets
import time
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import quote

import sqlalchemy as sa

from modora import _, ui, view
from modora.addons.base.models.sys_event import _loads, _models, subscriptions_changed
from modora.addons.base.models.sys_script import collect_output
from modora.exceptions import ValidationError
from modora.orm import api, fields, models
from modora.orm import events as ev

ADMIN = "base.group_admin"

MAX_DEPTH = 5
"""Rules a chain of rules may hold: a rule started by this many others does not run."""

TRIGGERS = [
    ("create", "Record created"),
    ("write", "Record changed"),
    ("create_or_write", "Record created or changed"),
    ("unlink", "Record deleted"),
    ("event", "Custom event"),
    ("time", "Time relative to a date"),
    ("webhook", "Inbound webhook"),
]
UNITS = [("minutes", "Minutes"), ("hours", "Hours"), ("days", "Days")]


def as_domain(value: Any) -> list[Any]:
    """A condition stored as JSON (``[["state", "=", "draft"]]``) as a domain."""
    domain = value or []
    if not isinstance(domain, list):
        raise ValueError("a domain is a list")
    return [tuple(term) if isinstance(term, list) else term for term in domain]


def check_condition(model: Any, value: Any) -> None:
    """Raise :class:`ValidationError` unless ``value`` is a condition on ``model``."""
    try:
        model.search_count(as_domain(value), limit=1)
    except (ValueError, TypeError, KeyError) as exc:
        raise ValidationError(_("The condition is not a valid domain: {exc}", exc=exc)) from None


class SysAutomationRule(models.Model):
    _name = "sys.automation_rule"
    _description = "Automation Rule"
    _order = "sequence, id"

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=10)
    model = fields.Selection(_models, required=True, index=True)
    trigger = fields.Selection(TRIGGERS, required=True, default="create")
    write_fields = fields.Char(
        "Changed fields", help="Comma-separated field names; empty: a change of any field."
    )
    event_name = fields.Char("Custom event")
    date_field = fields.Char(help="The Date or Datetime field the time is relative to.")
    offset = fields.Integer(help="Time after the date (negative: before it).")
    offset_unit = fields.Selection(UNITS, default="days")
    domain = fields.Json("Condition", help='A domain, e.g. [["state", "=", "draft"]].')
    action_ids = fields.One2many("sys.automation_action", "rule_id", string="Actions")
    batch_size = fields.Integer(default=500, help="Records handled by one job at most.")
    last_check = fields.Datetime("Checked until", readonly=True)
    token = fields.Char(default=lambda self: secrets.token_urlsafe(18), copy=False, readonly=True,
                        groups=ADMIN)  # fmt: skip
    secret = fields.Char(default=lambda self: secrets.token_urlsafe(32), copy=False, groups=ADMIN)
    url = fields.Char("Webhook URL", compute="_compute_url")
    run_ids = fields.One2many("sys.automation_run", "rule_id", string="Runs")

    _token_unique = models.UniqueIndex("token", message="Two automation rules share a token.")

    @api.depends("token")
    def _compute_url(self) -> None:
        base = (self.env["sys.config"].sudo().get_param("web.base_url") or "").rstrip("/")
        database = quote(self.env.registry.database.name or "", safe="")
        for rule in self:
            path = f"/web/hooks/{rule.token}?db={database}" if rule.token else ""
            rule.url = f"{base}{path}" if path else False

    @api.constrains("model", "trigger", "write_fields", "event_name", "date_field", "domain",
                    "batch_size")  # fmt: skip
    def _check_rule(self) -> None:
        for rule in self:
            if rule.model not in self.env.registry:
                raise ValidationError(_("Unknown model {model}.", model=rule.model))
            model = self.env[rule.model]
            unknown = [n for n in ev.parse_names(rule.write_fields) if n not in model._fields]
            if unknown:
                raise ValidationError(
                    _("Changed fields: {unknown} not found.", unknown=", ".join(unknown))
                )
            if rule.trigger == "event" and (not rule.event_name or rule.event_name in ev.KINDS):
                raise ValidationError(_("A custom event trigger needs the event's name."))
            if rule.trigger == "time":
                field = model._fields.get(rule.date_field or "")
                if field is None or field.type not in ("date", "datetime") or not field.saved:
                    raise ValidationError(
                        _("A time trigger needs a stored Date or Datetime field.")
                    )
            if rule.batch_size < 1:
                raise ValidationError(_("The batch size is at least 1."))
            check_condition(model, rule.domain)

    def _condition(self) -> list[Any]:
        return as_domain(self.domain)

    # rules on events change what the ORM records
    def create(self, vals_list: Any) -> Any:
        rules = super().create(vals_list)
        subscriptions_changed(self)
        rules._wake_time_rules()
        return rules

    def write(self, vals: Any) -> bool:
        result = super().write(vals)
        subscriptions_changed(self)
        if not vals.keys() <= {"last_check"}:  # what every run writes
            self._wake_time_rules()
        if vals.get("trigger") == "time" or "date_field" in vals:
            self.filtered(lambda r: r.trigger == "time").write({"last_check": False})
        return result

    def unlink(self) -> bool:
        result = super().unlink()
        subscriptions_changed(self)
        return result

    # ------------------------------------------------------------ triggers
    @api.private
    def _from_events(self, rows: list[Any]) -> int:
        """Queue the runs of the active event rules for outbox event ``rows`` (from
        ``sys.event._dispatch``); returns how many runs were queued."""
        rules = self.search(
            [("active", "=", True), ("trigger", "in", list(ev.RULE_TRIGGERS))]
        )  # fmt: skip
        queued = 0
        for rule in rules:
            interest = ev.rule_interest(rule.trigger, rule.write_fields, rule.event_name)
            todo: dict[tuple[int, ...], list[int]] = {}
            guarded: dict[tuple[int, ...], int] = {}
            for row in rows:
                names = _loads(row.field_names) or []
                if row.model != rule.model or not ev.matches(
                    row.event, names, interest.create, interest.write is not None,
                    sorted(interest.write or ()), interest.unlink, sorted(interest.custom),
                ):  # fmt: skip
                    continue
                chain = tuple(_loads(row.chain) or ())
                ids = _loads(row.res_ids) or []
                if rule.id in chain or len(chain) >= MAX_DEPTH:
                    guarded[chain] = guarded.get(chain, 0) + len(ids)
                else:
                    todo.setdefault(chain, []).extend(ids)
            for chain, count in guarded.items():
                rule._log("guarded", count, chain=chain,
                          error="Stopped by the loop guard: the rule caused this change.")  # fmt: skip
            for chain, ids in todo.items():
                queued += rule._queue(list(dict.fromkeys(ids)), chain)
        return queued

    @api.private
    def _queue(self, ids: list[int], chain: tuple[int, ...] = ()) -> int:
        """Queue one job per batch of ``ids``; returns how many."""
        self.ensure_one()
        batches = list(itertools.batched(ids, max(self.batch_size, 1), strict=False))
        for batch in batches:
            self.with_delay(priority=15, description=f"Automation: {self.name}")._run(
                list(batch), list(chain)
            )
        return len(batches)

    @api.private
    def _wake_time_rules(self) -> None:
        """The scheduled action rests while there is no time rule."""
        if any(rule.active and rule.trigger == "time" for rule in self):
            self.env["sys.cron"]._wake("sys.automation_rule", "_run_time_rules")

    @api.private
    def _time_rules_needed(self) -> Any:
        found = self.search_count([("active", "=", True), ("trigger", "=", "time")], limit=1)
        return fields.Datetime.now() if found else None

    @api.private
    @api.needed("_time_rules_needed")
    def _run_time_rules(self) -> int:
        """Queue the runs of time rules (these, or all active ones) whose moment came since they
        were last checked (a scheduled action); returns how many jobs were queued."""
        now = fields.Datetime.now()
        queued = 0
        rules = self or self.search([("active", "=", True), ("trigger", "=", "time")])
        for rule in rules:
            since = rule.last_check or rule.create_date or now
            delta = timedelta(**{rule.offset_unit or "days": rule.offset or 0})
            low, high = since - delta, now - delta
            model = self.env[rule.model]
            field = model._fields[rule.date_field]
            if field.type == "date":
                bounds: tuple[date | datetime, date | datetime] = (low.date(), high.date())
            else:
                bounds = (low, high)
            domain = [*rule._condition(), (rule.date_field, ">", bounds[0]),
                      (rule.date_field, "<=", bounds[1])]  # fmt: skip
            ids = model.search(domain, order="id").ids
            if ids:
                queued += rule._queue(ids)
            rule.last_check = now
        return queued

    @api.private
    def _from_webhook(self, payload: Any) -> dict[str, Any]:
        """An inbound webhook call: run on the records whose ``ids`` (or ``id``) it sends."""
        self.ensure_one()
        raw = payload.get("ids", [payload.get("id")]) if isinstance(payload, dict) else payload
        if not isinstance(raw, list) or not all(isinstance(i, int) for i in raw if i is not None):
            raise ValidationError(_('Send {"ids": [record ids]} or {"id": record id}.'))
        ids = [i for i in raw if isinstance(i, int)]
        return {"queued": self.sudo()._queue(ids) if ids else 0, "records": len(ids)}

    # ------------------------------------------------------------ running
    @api.private
    def _run(self, ids: list[int], chain: list[int] | None = None) -> int:
        """Run the actions on the records among ``ids`` that match the condition (a job);
        returns how many records they ran on."""
        self.ensure_one()
        if not self.active:
            return 0
        started = time.monotonic()
        running = (*(chain or ()), self.id)
        env = self.env(su=True, context={**self.env.context, ev.CHAIN: list(running)})
        model = env[self.model]
        records = model.search([("id", "in", list(ids)), *self._condition()], order="id")
        state, error = "done", ""
        notes: list[str] = []
        with collect_output() as lines:
            try:
                with env.cr.savepoint():
                    notes = self.action_ids.with_env(env)._run_on(records)
            except Exception as exc:  # logged: the job itself succeeds
                state, error = "failed", f"{type(exc).__name__}: {exc}"
        if state == "done" and notes:  # an action left some records out
            state, error = "partial", "\n".join(notes)
        self._log(state, len(records), chain=tuple(chain or ()), error=error,
                  duration=time.monotonic() - started, output="\n".join(lines))  # fmt: skip
        return len(records)

    @api.private
    def _log(
        self, state: str, count: int, *, chain: tuple[int, ...] = (), error: str = "",
        duration: float = 0.0, output: str = "",
    ) -> None:  # fmt: skip
        self.env["sys.automation_run"].sudo().create({
            "rule_id": self.id, "state": state, "record_count": count,
            "chain": list(chain), "error": error or False, "output": output or False,
            "duration_ms": int(duration * 1000),
        })  # fmt: skip

    def action_check_now(self) -> bool:
        """Check time rules now instead of waiting for the scheduled action."""
        self.check_access("write")
        rules = self.filtered(lambda r: r.trigger == "time" and r.active)
        if rules:
            rules.sudo()._run_time_rules()
        return True

    # ------------------------------------------------------------ views
    @view(id="automation_rule_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("sequence", widget="handle"), ui.field("name"), ui.field("model"),
            ui.field("trigger"), ui.field("active", optional="hide"),
        )  # fmt: skip

    @view(id="automation_rule_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("name"), ui.field("model"), ui.field("active"),
                             ui.field("batch_size"), name="main"),
                    ui.group(
                        ui.field("trigger"),
                        ui.field("write_fields",
                                 invisible="trigger not in ('write', 'create_or_write')"),
                        ui.field("event_name", invisible="trigger != 'event'"),
                        ui.field("date_field", invisible="trigger != 'time'"),
                        ui.field("offset", invisible="trigger != 'time'"),
                        ui.field("offset_unit", invisible="trigger != 'time'"),
                        ui.field("last_check", invisible="trigger != 'time'"),
                        ui.field("url", invisible="trigger != 'webhook'"),
                        ui.field("secret", readonly=True, invisible="trigger != 'webhook'"),
                        name="trigger",
                    ),
                ),
                ui.group(ui.field("domain", placeholder='[["state", "=", "draft"]]'),
                         name="condition"),
                ui.notebook(
                    ui.page("Actions", ui.field("action_ids", ui.list(
                        ui.field("sequence", widget="handle"), ui.field("kind"),
                        ui.field("values", invisible="kind != 'set_values'"),
                        ui.field("method", invisible="kind != 'call_method'"),
                        ui.field("webhook_id", invisible="kind != 'webhook'"),
                        ui.field("script_id", invisible="kind != 'script'"),
                        editable="bottom",
                    )), name="actions"),
                    ui.page("Runs", ui.field("run_ids", ui.list(
                        ui.field("create_date", string="Date"), ui.field("state", widget="badge"),
                        ui.field("record_count"), ui.field("duration_ms"), ui.field("error"),
                        ui.field("output"),
                    ), readonly=True), name="runs"),
                ),
            )
        )  # fmt: skip

    @view(id="automation_rule_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name"), ui.field("model"), ui.group_by("model"), ui.group_by("trigger")
        )


ACTION_KINDS = [
    ("set_values", "Set values"),
    ("call_method", "Call a method"),
    ("webhook", "Send to a webhook"),
    ("script", "Run a script"),
]


class SysAutomationAction(models.Model):
    """One typed action: a step of an automation rule, or of an action on records (a
    ``sys.action`` of the type ``server``)."""

    _name = "sys.automation_action"
    _description = "Automation Action"
    _order = "sequence, id"

    rule_id = fields.Many2one("sys.automation_rule", ondelete="cascade", index=True)
    action_id = fields.Many2one("sys.action", "Action on records", ondelete="cascade", index=True)
    model = fields.Selection(_models, compute="_compute_model")
    sequence = fields.Integer(default=10)
    kind = fields.Selection(ACTION_KINDS, required=True, default="set_values")
    values = fields.Json(help='Field values to write, e.g. {"state": "done"}.')
    method = fields.Char(help="A method of the model marked @api.automatable.")
    webhook_id = fields.Many2one("sys.webhook", ondelete="restrict")
    script_id = fields.Many2one("sys.script", ondelete="restrict")
    summary = fields.Char(compute="_compute_summary")

    @api.depends("rule_id.model", "action_id.res_model")
    def _compute_model(self) -> None:
        for action in self:
            action.model = action.rule_id.model or action.action_id.res_model

    @api.depends("kind", "values", "method", "webhook_id", "script_id")
    def _compute_summary(self) -> None:
        for action in self:
            action.summary = action._describe()

    def _describe(self) -> str:
        if self.kind == "set_values":
            return ", ".join(f"{k} = {v!r}" for k, v in (self.values or {}).items())
        if self.kind == "call_method":
            return f"{self.method or ''}()"
        if self.kind == "webhook":
            return self.webhook_id.name or ""
        if self.kind == "script":
            return self.script_id.name or ""
        return ""

    def write(self, vals: Any) -> bool:
        """A step taken off its rule or action (``Command.clear``) goes: alone it is nothing."""
        steps = self
        if "rule_id" in vals or "action_id" in vals:
            gone = self.filtered(
                lambda step: (
                    not vals.get("rule_id", step.rule_id.id)
                    and not vals.get("action_id", step.action_id.id)
                )
            )
            gone.unlink()
            steps -= gone
        parent: Any = super(SysAutomationAction, steps)
        return parent.write(vals)

    @api.constrains("kind", "values", "method", "webhook_id", "script_id", "rule_id", "action_id")
    def _check_action(self) -> None:
        for action in self:
            if bool(action.rule_id) == bool(action.action_id):
                raise ValidationError(_("A step belongs to one automation rule or one action."))
            action._check_kind()

    def _check_kind(self) -> None:
        """Check the settings of this action's kind (extended by addons adding kinds)."""
        model_name = self.model
        if model_name not in self.env.registry:
            return
        model = self.env[model_name]
        if self.kind == "set_values":
            values = self.values
            if not isinstance(values, dict) or not values:
                raise ValidationError(_('Set values needs an object of values, {"field": value}.'))
            for name in values:
                field = model._fields.get(name)
                if field is None or (field.compute and not field.inverse):
                    raise ValidationError(
                        _(
                            "{model_name} has no field {value} to set.",
                            model_name=model_name,
                            value=name,
                        )
                    )
        elif self.kind == "call_method":
            if not api.is_automatable(type(model), self.method or ""):
                raise ValidationError(
                    _(
                        "{model_name}.{method} is not a method marked @api.automatable.",
                        model_name=model_name,
                        method=self.method,
                    )
                )
        elif self.kind == "webhook" and not self.webhook_id:
            raise ValidationError(_("Choose the webhook to send the records to."))
        elif self.kind == "script":
            if not self.script_id:
                raise ValidationError(_("Choose the script to run."))
            if self.script_id.model != model_name:
                raise ValidationError(
                    _(
                        "The script {script_id} is not for {model} records.",
                        script_id=self.script_id.name,
                        model=model._description,
                    )
                )

    @api.private
    def _run_on(self, records: Any) -> list[str]:
        """Apply these steps in order to ``records``, with the rights of ``records``'
        environment; returns what they left out."""
        steps = self.sudo().sorted(lambda step: (step.sequence, step.id))
        return [note for step in steps if (note := step._apply(records))]

    @api.private
    def _apply(self, records: Any) -> str | None:
        """Run the action on ``records`` (all of them at once where it can); returns a note
        when it left some of them out (the run is then logged as partly done)."""
        if not records:
            return None
        if self.kind == "set_values":
            records.write(dict(self.values or {}))
        elif self.kind == "call_method":
            getattr(records, self.method)()
        elif self.kind == "script":
            self.script_id._run_on(records)
        elif self.kind == "webhook":
            source = self.rule_id or self.action_id
            kind = "rule" if self.rule_id else "action"
            now = fields.Datetime.now().isoformat()
            entries = [
                {"id": f"{kind}{source.id}-{now}-{rid}", "event": "automation", kind: source.name,
                 "model": records._name, "record_id": rid, "date": now}
                for rid in records.ids
            ]  # fmt: skip
            deliveries = self.webhook_id.sudo()._deliveries(entries)
            if deliveries:
                deliveries.with_delay(priority=10, description="Send webhooks")._send()
        return None

    @view(id="automation_action_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("kind"), ui.field("sequence"), name="main"),
                    ui.group(
                        ui.field("values", invisible="kind != 'set_values'",
                                 placeholder='{"field": "value"}'),
                        ui.field("method", invisible="kind != 'call_method'"),
                        ui.field("webhook_id", invisible="kind != 'webhook'"),
                        ui.field("script_id", invisible="kind != 'script'"),
                        name="settings",
                    ),
                ),
            )
        )  # fmt: skip


class SysAutomationRun(models.Model):
    _name = "sys.automation_run"
    _description = "Automation Run"
    _order = "id desc"

    rule_id = fields.Many2one("sys.automation_rule", ondelete="cascade", index=True)
    action_id = fields.Many2one("sys.action", "Action on records", ondelete="cascade", index=True)
    script_id = fields.Many2one("sys.script", "Scheduled script", ondelete="set null", index=True)
    user_id = fields.Many2one("auth.user", "Run by", ondelete="set null",
                              help="Who ran an action on records or a scheduled script.")  # fmt: skip
    state = fields.Selection(
        [
            ("done", "Done"),
            ("partial", "Partly done"),
            ("failed", "Failed"),
            ("guarded", "Stopped by the loop guard"),
        ],
        required=True,
    )
    record_count = fields.Integer("Records")
    chain = fields.Json(help="The rules whose actions caused this run.")
    error = fields.Text()
    output = fields.Text(help="What scripts logged.")
    duration_ms = fields.Integer("Duration (ms)")

    @api.private
    def _gc(self) -> int:
        """Delete runs older than 30 days."""
        table = self._sa_table
        limit = fields.Datetime.now() - timedelta(days=30)
        stmt = sa.delete(table).where(table.c.create_date < limit)
        return int(self.env.cr.execute(stmt).rowcount or 0)  # type: ignore[attr-defined]

    @view(id="automation_run_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("create_date", string="Date"), ui.field("rule_id"), ui.field("action_id"),
            ui.field("script_id", optional="hide"), ui.field("user_id"),
            ui.field("state", widget="badge"), ui.field("record_count"),
            ui.field("duration_ms"), ui.field("error"), ui.field("output", optional="hide"),
            create=False,
        )  # fmt: skip

    @view(id="automation_run_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("rule_id"), ui.field("action_id"), ui.field("script_id"),
            ui.field("user_id"),
            ui.filter("failed", "Failed", domain=[("state", "in", ["failed", "guarded"])]),
            ui.group_by("rule_id"), ui.group_by("action_id"), ui.group_by("state"),
        )  # fmt: skip
