# SPDX-License-Identifier: Apache-2.0
"""Queued jobs: method calls run later by ``modora jobs`` workers (ARCHITECTURE §9.1).

``records.with_delay(...).method(*args)`` stores a ``sys.job`` row; a worker claims it, runs
``env[model].browse(record_ids).method(*args, **kwargs)`` as the user who queued it, and marks
it done in the same transaction as the job's own changes. A failing job is retried later with
growing delays; after ``max_retries`` it stays ``failed`` (the dead-letter state) with its
traceback, until someone requeues it. :class:`modora.exceptions.UserError` failures are
deterministic and are not retried.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

import sqlalchemy as sa

from modora import _, ui, view
from modora.db.listen import notify
from modora.exceptions import UserError
from modora.orm import api, fields, models

NOTIFY_CHANNEL = "sys_job"
"""PostgreSQL notification channel signalled when jobs are queued."""

JOB_STATES = [
    ("pending", "Pending"),
    ("started", "Started"),
    ("done", "Done"),
    ("failed", "Failed"),
    ("cancelled", "Cancelled"),
]

RECORDS_KEY = "__records__"


def encode_value(value: Any) -> Any:
    """A JSON form of job arguments: recordsets become ``{"__records__": model, "ids": [...]}``."""
    if isinstance(value, models.BaseModel):
        return {RECORDS_KEY: value._name, "ids": list(value.ids)}
    if isinstance(value, dict):
        return {str(key): encode_value(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [encode_value(item) for item in value]
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def decode_value(env: Any, value: Any) -> Any:
    """Job arguments back from their JSON form (recordsets in ``env``)."""
    if isinstance(value, dict):
        if set(value) == {RECORDS_KEY, "ids"}:
            return env[value[RECORDS_KEY]].browse(value["ids"])
        return {key: decode_value(env, item) for key, item in value.items()}
    if isinstance(value, list):
        return [decode_value(env, item) for item in value]
    return value


class SysJob(models.Model):
    _name = "sys.job"
    _description = "Job"
    _order = "id desc"

    name = fields.Char(required=True)
    uuid = fields.Char(required=True, copy=False, readonly=True, index=True)
    state = fields.Selection(JOB_STATES, default="pending", required=True, index=True)
    queue = fields.Char(default="default", required=True)
    priority = fields.Integer(default=10, help="Lower numbers run first.")
    eta = fields.Datetime(string="Not before", required=True)
    model = fields.Char(required=True)
    method = fields.Char(required=True)
    record_ids = fields.Json(string="Records")
    args = fields.Json(string="Arguments")
    kwargs = fields.Json(string="Keyword arguments")
    context = fields.Json()
    user_id = fields.Many2one("auth.user", string="User", ondelete="cascade", index=True)
    company_id = fields.Many2one("org.company", string="Company", ondelete="set null")
    retry = fields.Integer(string="Attempts failed", readonly=True)
    max_retries = fields.Integer(default=5, help="Failures retried before the job fails.")
    exc_info = fields.Text(string="Error", readonly=True)
    result = fields.Json(readonly=True)
    date_started = fields.Datetime(readonly=True)
    date_done = fields.Datetime(string="Finished", readonly=True)
    worker = fields.Char(readonly=True, help="host:pid of the worker that ran the job last.")
    cron_id = fields.Many2one("sys.cron", string="Scheduled action", ondelete="set null")

    _uuid_unique = models.UniqueIndex("uuid")
    _claim_idx = models.Index("state", "queue", "priority", "eta")

    # ------------------------------------------------------------ queueing
    @api.private
    def _enqueue(
        self,
        records: models.BaseModel,
        method: str,
        args: tuple[Any, ...] | list[Any] = (),
        kwargs: dict[str, Any] | None = None,
        *,
        priority: int = 10,
        eta: datetime | timedelta | float | None = None,
        queue: str = "default",
        max_retries: int = 5,
        description: str | None = None,
        cron_id: int | None = None,
    ) -> Any:
        """Queue ``records.method(*args, **kwargs)``; returns the ``sys.job`` record."""
        if method.startswith("__") or not callable(getattr(type(records), method, None)):
            raise ValueError(f"{records._name} has no method {method!r} to run as a job")
        env = records.env
        now = fields.Datetime.now()
        if eta is None:
            when = now
        elif isinstance(eta, datetime):
            when = eta.replace(microsecond=0)
        elif isinstance(eta, timedelta):
            when = now + eta
        else:
            when = now + timedelta(seconds=float(eta))
        context = {
            key: value
            for key, value in env.context.items()
            if key not in ("session_id",) and _is_json(value)
        }
        company = env.company
        job = self.sudo().create(
            {
                "name": description or f"{records._name}.{method}",
                "uuid": str(uuid.uuid4()),
                "queue": queue,
                "priority": priority,
                "eta": when,
                "model": records._name,
                "method": method,
                "record_ids": list(records.ids),
                "args": encode_value(list(args)),
                "kwargs": encode_value(dict(kwargs or {})),
                "context": context,
                "user_id": env.uid,
                "company_id": company.id if company else False,
                "max_retries": max_retries,
                "cron_id": cron_id or False,
            }
        )
        self._signal_workers()
        return job.with_env(self.env)

    @api.private
    def _signal_workers(self) -> None:
        """Wake the workers (``NOTIFY sys_job`` on PostgreSQL) when the transaction commits."""
        cr = self.env.cr
        if not cr.precommit.data.get("sys.job"):
            cr.precommit.data["sys.job"] = True
            cr.precommit.add(lambda: notify(cr, NOTIFY_CHANNEL))

    # ------------------------------------------------------------ actions
    def requeue(self) -> bool:
        """Run failed, cancelled or finished jobs again (from their first attempt)."""
        self.write(
            {"state": "pending", "retry": 0, "eta": fields.Datetime.now(), "exc_info": False}
        )
        self._signal_workers()
        return True

    def cancel(self) -> bool:
        """Cancel jobs that have not run yet (or failed)."""
        for job in self:
            if job.state not in ("pending", "failed"):
                raise UserError(
                    _(
                        "Job {job} is {state} and cannot be cancelled.",
                        job=job.name,
                        state=job.state,
                    )
                )
        self.write({"state": "cancelled"})
        return True

    # ------------------------------------------------------------ maintenance
    @api.private
    def _gc(self, days: int = 7) -> int:
        """Delete jobs that finished (done or cancelled) more than ``days`` ago."""
        table = self._sa_table
        limit = fields.Datetime.now() - timedelta(days=days)
        self.flush_model()
        result = self.env.cr.execute(
            sa.delete(table).where(
                table.c.state.in_(["done", "cancelled"]),
                sa.or_(table.c.date_done < limit, table.c.write_date < limit),
            )
        )
        self.invalidate_model()
        return int(result.rowcount or 0)  # type: ignore[attr-defined]

    @view(id="job_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("name"), ui.field("model"), ui.field("method"), ui.field("user_id"),
            ui.field("eta"), ui.field("retry"), ui.field("state", widget="badge"),
            create=False,
        )  # fmt: skip

    @view(id="job_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(
                ui.button("requeue", string="Run again",
                          invisible="state not in ('failed', 'cancelled', 'done')"),
                ui.button("cancel", string="Cancel", invisible="state not in ('pending', 'failed')"),
                ui.field("state", widget="statusbar"),
            ),
            ui.sheet(
                ui.group(
                    ui.group(ui.field("name"), ui.field("model"), ui.field("method"),
                             ui.field("record_ids"), ui.field("user_id"), ui.field("company_id"),
                             name="call"),
                    ui.group(ui.field("queue"), ui.field("priority"), ui.field("eta"),
                             ui.field("retry"), ui.field("max_retries"), ui.field("date_started"),
                             ui.field("date_done"), ui.field("worker"), ui.field("cron_id"),
                             name="run"),
                ),
                ui.notebook(
                    ui.page("Arguments", ui.group(ui.field("args"), ui.field("kwargs"),
                                                  ui.field("context"), name="arguments"),
                            name="arguments"),
                    ui.page("Result", ui.group(ui.field("result"), name="result"), name="result"),
                    ui.page("Error", ui.field("exc_info", nolabel=True), name="error"),
                ),
            ),
            create=False,
        )  # fmt: skip

    @view(id="job_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name"), ui.field("model"), ui.field("method"), ui.field("uuid"),
            ui.filter("pending", "Pending", domain=[("state", "=", "pending")]),
            ui.filter("failed", "Failed", domain=[("state", "=", "failed")]),
            ui.filter("done", "Done", domain=[("state", "=", "done")]),
            ui.group_by("state"), ui.group_by("queue"), ui.group_by("model"),
        )  # fmt: skip


def _is_json(value: Any) -> bool:
    if value is None or isinstance(value, str | int | float | bool):
        return True
    if isinstance(value, list | tuple):
        return all(_is_json(item) for item in value)
    if isinstance(value, dict):
        return all(isinstance(k, str) and _is_json(v) for k, v in value.items())
    return False
