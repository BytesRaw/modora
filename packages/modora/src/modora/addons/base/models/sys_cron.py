# SPDX-License-Identifier: Apache-2.0
"""Scheduled actions: method calls queued as jobs at regular intervals (ARCHITECTURE §9.1).

A ``sys.cron`` names a model method (it never evaluates stored code). When its ``nextcall``
is due, a job worker moves ``nextcall`` to the next time after now (missed runs are not
repeated) and queues one ``sys.job`` for the call, which then runs, retries and fails like
any other job. Moving ``nextcall`` is a compare-and-set on its old value, so when several
workers (or processes) look at the same due cron, exactly one queues it.
"""

from __future__ import annotations

import calendar
from datetime import datetime, timedelta
from typing import Any

import sqlalchemy as sa

from modora.exceptions import ValidationError
from modora.orm import SUPERUSER_ID, api, fields, models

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


class SysCron(models.Model):
    _name = "sys.cron"
    _description = "Scheduled action"
    _order = "priority, name, id"

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    model = fields.Char(required=True)
    method = fields.Char(required=True, help="Method of the model called on an empty recordset.")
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

    @api.constrains("model", "method", "interval_number")
    def _check_target(self) -> None:
        for cron in self:
            if cron.interval_number < 1:
                raise ValidationError(f"{cron.name}: the interval must be at least 1.")
            if cron.model not in self.env.registry:
                raise ValidationError(f"{cron.name}: unknown model {cron.model!r}.")
            target = getattr(self.env.registry[cron.model], cron.method or "", None)
            if not cron.method or cron.method.startswith("__") or not callable(target):
                raise ValidationError(f"{cron.name}: {cron.model} has no method {cron.method!r}.")

    # ------------------------------------------------------------ running
    def run_now(self) -> bool:
        """Queue a run of each cron now (its schedule does not change)."""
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
                list(self.args or []),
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
                table.c.id, table.c.nextcall, table.c.interval_number, table.c.interval_type
            ).where(table.c.active.is_(True), table.c.nextcall <= now)
        ).fetchall()
        queued = 0
        for row in rows:
            following = next_call(row.nextcall, row.interval_number, row.interval_type, now)
            result = self.env.cr.execute(
                sa.update(table)
                .where(table.c.id == row.id, table.c.nextcall == row.nextcall)
                .values(nextcall=following, lastcall=now)
            )
            if result.rowcount == 1:  # type: ignore[attr-defined]
                self.invalidate_model(["nextcall", "lastcall"])
                self.sudo().browse(row.id)._queue_run()
                queued += 1
        return queued
