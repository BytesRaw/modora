# SPDX-License-Identifier: Apache-2.0
"""Scheduled actions: method calls queued as jobs at regular intervals (ARCHITECTURE §9.1).

A ``sys.cron`` names a model method, or a script (``sys.script``). When its ``nextcall``
is due, a job worker moves ``nextcall`` to the next time after now (missed runs are not
repeated) and queues one ``sys.job`` for the call, which then runs, retries and fails like
any other job. Moving ``nextcall`` is a compare-and-set on its old value, so when several
workers (or processes) look at the same due cron, exactly one queues it.
"""

from __future__ import annotations

import calendar
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

import sqlalchemy as sa

from modora import _, ui, view
from modora.exceptions import ValidationError
from modora.orm import SUPERUSER_ID, api, fields, models

SCRIPT_METHOD = "_run_scheduled"
REST = timedelta(hours=1)
"""How long a scheduled action with nothing to do rests at most (``@api.needed``)."""
INTERVAL_TYPES = [
    ("minutes", "Minutes"),
    ("hours", "Hours"),
    ("days", "Days"),
    ("weeks", "Weeks"),
    ("months", "Months"),
]


def add_interval(moment: datetime, number: int, kind: str) -> datetime:
    """``moment`` plus ``number`` intervals of ``kind`` (months keep the day where possible)."""
    if kind == "months":
        month = moment.month - 1 + number
        year = moment.year + month // 12
        month = month % 12 + 1
        day = min(moment.day, calendar.monthrange(year, month)[1])
        return moment.replace(year=year, month=month, day=day)
    unit = {"minutes": "minutes", "hours": "hours", "days": "days", "weeks": "weeks"}[kind]
    return moment + timedelta(**{unit: number})


def next_call(nextcall: datetime, number: int, kind: str, now: datetime) -> datetime:
    """The first ``nextcall + k intervals`` (k ≥ 1) after ``now``."""
    following = add_interval(nextcall, number, kind)
    if following > now:
        return following
    if kind != "months":  # jump over the missed runs at once
        step = add_interval(nextcall, number, kind) - nextcall
        missed = (now - nextcall) // step
        following = nextcall + step * missed
    while following <= now:
        following = add_interval(following, number, kind)
    return following


def _script_call(vals: Mapping[str, Any]) -> dict[str, Any]:
    """``vals`` with the method that runs a chosen script."""
    if not vals.get("script_id"):
        return dict(vals)
    return {**vals, "model": "sys.script", "method": SCRIPT_METHOD, "args": None}


class SysCron(models.Model):
    _name = "sys.cron"
    _description = "Scheduled action"
    _order = "priority, name, id"

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    model = fields.Char(required=True)
    method = fields.Char(required=True, help="Method of the model called on an empty recordset.")
    script_id = fields.Many2one("sys.script", "Script", ondelete="restrict",
                                help="Runs this script instead of a method.")  # fmt: skip
    args = fields.Json(string="Arguments", help="Positional arguments (a JSON list).")
    interval_number = fields.Integer(string="Every", default=1, required=True)
    interval_type = fields.Selection(INTERVAL_TYPES, default="days", required=True)
    nextcall = fields.Datetime(
        string="Next run", required=True, default=fields.Datetime.now, index=True
    )
    lastcall = fields.Datetime(string="Last run", readonly=True)
    user_id = fields.Many2one(
        "auth.user", string="Run as", default=SUPERUSER_ID, required=True, ondelete="restrict"
    )
    priority = fields.Integer(default=10, help="Priority of the queued jobs (lower first).")
    queue = fields.Char(default="cron", required=True)
    max_retries = fields.Integer(default=0, help="Failures retried before the run fails.")
    job_ids = fields.One2many("sys.job", "cron_id", string="Runs")

    @api.onchange("script_id")
    def _onchange_script(self) -> None:
        if self.script_id:
            self.model, self.method, self.args = "sys.script", SCRIPT_METHOD, None

    def create(self, vals_list: Any) -> Any:
        rows = [vals_list] if isinstance(vals_list, Mapping) else list(vals_list)
        return super().create([_script_call(vals) for vals in rows])

    def write(self, vals: Any) -> bool:
        return super().write(_script_call(vals))

    @api.constrains("model", "method", "interval_number", "script_id")
    def _check_target(self) -> None:
        for cron in self:
            if cron.interval_number < 1:
                raise ValidationError(_("{cron}: the interval must be at least 1.", cron=cron.name))
            if cron.model not in self.env.registry:
                raise ValidationError(
                    _("{cron}: unknown model {model!r}.", cron=cron.name, model=cron.model)
                )
            target = getattr(self.env.registry[cron.model], cron.method or "", None)
            if not cron.method or cron.method.startswith("__") or not callable(target):
                raise ValidationError(
                    _(
                        "{cron}: {model} has no method {method!r}.",
                        cron=cron.name,
                        model=cron.model,
                        method=cron.method,
                    )
                )
            if (cron.model == "sys.script") != bool(cron.script_id):
                raise ValidationError(
                    _("{cron}: choose either a script or a method.", cron=cron.name)
                )

    # ------------------------------------------------------------ running
    def run_now(self) -> bool:
        """Queue a run of each cron now (its schedule does not change)."""
        self.check_access("write")
        for cron in self:
            cron.sudo()._queue_run()
        return True

    @api.private
    def _queue_run(self) -> Any:
        self.ensure_one()
        env = self.env(user=self.user_id.id, su=self.user_id.id == SUPERUSER_ID)
        return (
            self.env["sys.job"]
            .sudo()
            ._enqueue(
                env[self.model],
                self.method,
                [self.script_id.id] if self.script_id else list(self.args or []),
                priority=self.priority,
                queue=self.queue,
                max_retries=self.max_retries,
                description=self.name,
                cron_id=self.id,
            )
            .with_env(self.env)
        )

    @api.private
    def _schedule_due(self, now: datetime | None = None) -> int:
        """Queue a job for every active cron that is due; returns how many were queued."""
        now = now or fields.Datetime.now()
        table = self._sa_table
        self.flush_model()
        rows = self.env.cr.execute(
            sa.select(
                table.c.id,
                table.c.nextcall,
                table.c.interval_number,
                table.c.interval_type,
                table.c.model,
                table.c.method,
            ).where(table.c.active.is_(True), table.c.nextcall <= now)
        ).fetchall()
        queued = 0
        for row in rows:
            following = next_call(row.nextcall, row.interval_number, row.interval_type, now)
            values: dict[str, Any] = {"nextcall": following, "lastcall": now}
            rest = self._rest_until(row.model, row.method, now)
            if rest is not None:
                values = {"nextcall": max(rest, now + timedelta(seconds=1))}
            result = self.env.cr.execute(
                sa.update(table)
                .where(table.c.id == row.id, table.c.nextcall == row.nextcall)
                .values(**values)
            )
            if rest is not None:
                self.invalidate_model(["nextcall"])
                continue
            if result.rowcount == 1:  # type: ignore[attr-defined]
                self.invalidate_model(["nextcall", "lastcall"])
                self.sudo().browse(row.id)._queue_run()
                queued += 1
        return queued

    @api.private
    def _rest_until(self, model: str, method: str, now: datetime) -> datetime | None:
        """Until when a scheduled action has nothing to do (``None``: it has, or does not say)."""
        if model not in self.env.registry:
            return None
        when = getattr(getattr(self.env.registry[model], method, None), "_needed", None)
        if when is None:
            return None
        moment = getattr(self.env[model].sudo(), when)()
        # "now" said by the method can be a second later than the one asked about
        if moment is not None and moment <= now + timedelta(seconds=1):
            return None
        return min(moment or now + REST, now + REST)

    @api.private
    def _is_on(self, model: str, method: str) -> bool:
        """Whether an active scheduled action calls the method."""
        return bool(
            self.sudo().search_count([("model", "=", model), ("method", "=", method)], limit=1)
        )

    @api.private
    def _wake(self, model: str, method: str) -> None:
        """There is something to do for the scheduled actions of a method: run them now, and at
        their usual intervals from then on."""
        crons = self.sudo().search([("model", "=", model), ("method", "=", method)])
        crons.write({"nextcall": fields.Datetime.now()})
        if crons:
            self.env["sys.job"]._signal_workers()

    @view(id="cron_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("name"), ui.field("model"), ui.field("method"), ui.field("interval_number"),
            ui.field("interval_type"), ui.field("nextcall"), ui.field("active"),
        )  # fmt: skip

    @view(id="cron_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("run_now", string="Run now")),
            ui.sheet(
                ui.group(
                    ui.group(ui.field("name"), ui.field("script_id"),
                             ui.field("model", invisible="script_id"),
                             ui.field("method", invisible="script_id"),
                             ui.field("args", invisible="script_id"),
                             ui.field("user_id"), name="call"),
                    ui.group(ui.field("interval_number"), ui.field("interval_type"),
                             ui.field("nextcall"), ui.field("lastcall"), ui.field("priority"),
                             ui.field("max_retries"), ui.field("active"), name="schedule"),
                ),
                ui.notebook(
                    ui.page("Runs", ui.field("job_ids", ui.list(
                        ui.field("date_done"), ui.field("state"), ui.field("retry")),
                        nolabel=True, readonly=True), name="runs"),
                ),
            )
        )  # fmt: skip

    @view(id="cron_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name"), ui.field("model"),
            ui.filter("archived", "Archived", domain=[("active", "=", False)]),
        )  # fmt: skip
