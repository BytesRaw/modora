# SPDX-License-Identifier: Apache-2.0
"""Runs and budgets: every call to a model is a run (who, which model, tokens, cost, time,
outcome), and budgets cap the tokens or cost of a user or a company per day and month."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import sqlalchemy as sa

from modora import _, ui, view
from modora.ai import Usage
from modora.exceptions import UserError
from modora.orm import api, fields, models

OUTCOMES = [
    ("running", "Running"),
    ("waiting", "Waiting for approval"),
    ("done", "Done"),
    ("error", "Failed"),
    ("limit", "Stopped at a limit"),
    ("cancelled", "Cancelled"),
]
#: Days runs are kept when ``ai.run_retention_days`` is not set.
RETENTION_DAYS = 400


class AiRun(models.Model):
    _name = "ai.run"
    _description = "AI run"
    _order = "date desc, id desc"
    _rec_name = "date"

    date = fields.Datetime(required=True, default=lambda self: fields.Datetime.now(), index=True)
    user_id = fields.Many2one("auth.user", string="User", ondelete="set null", index=True,
                              help="Empty once the user is removed; the usage still counts.")  # fmt: skip
    company_id = fields.Many2one("org.company", string="Company", required=True,
                                 ondelete="cascade")  # fmt: skip
    llm_id = fields.Many2one("ai.llm", string="Model", ondelete="set null")
    chat_id = fields.Many2one("ai.chat", string="Chat", ondelete="set null", index=True)
    purpose = fields.Char(help="What the run was for: agent, fast, test, automation, …")
    input_tokens = fields.Integer("Input tokens")
    output_tokens = fields.Integer("Output tokens")
    cache_read_tokens = fields.Integer("Cached input tokens")
    cache_write_tokens = fields.Integer("Cache write tokens")
    tokens = fields.Integer("Tokens", help="All tokens of the run.")
    cost = fields.Float("Cost (USD)", digits=(12, 6))
    duration = fields.Float("Duration (s)", digits=(12, 3))
    steps = fields.Integer(help="Calls to the model in the run.")
    tool_calls = fields.Json("Tool calls", help="Each tool called: its name, arguments and result.")
    outcome = fields.Selection(OUTCOMES, required=True, default="running")
    error = fields.Text()

    _company_date_idx = models.Index("company_id", "date")

    # ------------------------------------------------------------ recording
    @api.model
    @api.private
    def _begin(self, llm: Any, purpose: str, chat: Any = None) -> Any:
        """Check the budgets of the current user and company, then record a running run."""
        self.env["ai.budget"]._check()
        return self.sudo().create({
            "user_id": self.env.uid, "company_id": self.env.company.id, "llm_id": llm.id,
            "chat_id": chat.id if chat else False, "purpose": purpose,
        })  # fmt: skip

    @api.private
    def _finish(self, usage: Usage, outcome: str, duration: float, error: str | None = None,
                steps: int = 1, tool_calls: list[Any] | None = None) -> None:  # fmt: skip
        """Record the usage, cost and outcome of a run."""
        self.ensure_one()
        run = self.sudo()
        run.write({
            "input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens,
            "cache_read_tokens": usage.cache_read_tokens,
            "cache_write_tokens": usage.cache_write_tokens,
            "tokens": usage.total, "cost": run.llm_id._cost(usage) if run.llm_id else 0.0,
            "duration": duration, "outcome": outcome, "error": error or False, "steps": steps,
            "tool_calls": tool_calls if tool_calls is not None else run.tool_calls,
        })  # fmt: skip

    @api.private
    def _add_usage(self, usage: Usage, duration: float = 0.0, steps: int = 0) -> None:
        """Add the usage of model calls of the run (its cost from the model's prices)."""
        self.ensure_one()
        run = self.sudo()
        cost = run.llm_id._cost(usage) if run.llm_id else 0.0
        run.write({
            "input_tokens": run.input_tokens + usage.input_tokens,
            "output_tokens": run.output_tokens + usage.output_tokens,
            "cache_read_tokens": run.cache_read_tokens + usage.cache_read_tokens,
            "cache_write_tokens": run.cache_write_tokens + usage.cache_write_tokens,
            "tokens": run.tokens + usage.total, "cost": run.cost + cost,
            "duration": run.duration + duration, "steps": run.steps + steps,
        })  # fmt: skip

    @api.private
    def _log_tool_call(self, entry: dict[str, Any]) -> None:
        self.ensure_one()
        run = self.sudo()
        run.tool_calls = [*(run.tool_calls or []), entry]

    # ------------------------------------------------------------ turns
    @api.private
    def _queue_turn(self) -> Any:
        """Queue the job that runs (or continues) the turn, as the run's user. Not retried:
        a failure is recorded on the run, and calling the model again would cost twice."""
        self.ensure_one()
        return self.with_delay(priority=0, max_retries=0,
                               description=f"Ora: turn of run {self.id}")._job_turn()  # fmt: skip

    @api.private
    def _job_turn(self) -> str:
        """(Job) run the turn: the model is called with no transaction open, each step in a
        short transaction of its own (:class:`modora.addons.ai.agent.Agent`)."""
        from modora.addons.ai.agent import Agent

        self.ensure_one()
        context = {k: v for k, v in self.env.context.items() if k != "job_final_attempt"}
        agent = Agent(self.env.registry, self.env.uid, context, self.id)
        with self.env.cr.outside():
            return agent.run()

    @api.private
    def _resume_when_decided(self) -> None:
        """Continue a waiting turn once none of its actions waits for the user."""
        for run in self:
            if run.sudo().outcome != "waiting":
                continue
            waiting = (
                self.env["ai.action"]
                .sudo()
                .search_count([("run_id", "=", run.id), ("state", "=", "pending")])
            )
            if not waiting:
                run._queue_turn()

    @api.model
    @api.private
    def _gc(self) -> int:
        """Delete runs older than ``ai.run_retention_days`` (default 400); returns how many."""
        days = self.env["sys.config"].sudo().get_param("ai.run_retention_days")
        try:
            keep = max(int(days or RETENTION_DAYS), 1)
        except ValueError:
            keep = RETENTION_DAYS
        table = self._sa_table
        limit = fields.Datetime.now() - timedelta(days=keep)
        result = self.env.cr.execute(sa.delete(table).where(table.c.date < limit))
        return int(result.rowcount or 0)  # type: ignore[attr-defined]

    @view(id="run_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("date"), ui.field("user_id"), ui.field("llm_id"), ui.field("purpose"),
            ui.field("tokens", sum="Total"), ui.field("cost", sum="Total"),
            ui.field("duration"), ui.field("outcome"), create=False, delete=False,
        )  # fmt: skip

    @view(id="run_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(
            ui.group(
                ui.group(ui.field("date"), ui.field("user_id"), ui.field("company_id"),
                         ui.field("chat_id"), ui.field("purpose"), ui.field("outcome"),
                         name="run"),
                ui.group(ui.field("llm_id"), ui.field("input_tokens"),
                         ui.field("output_tokens"), ui.field("cache_read_tokens"),
                         ui.field("cache_write_tokens"), ui.field("tokens"), ui.field("cost"),
                         ui.field("duration"), ui.field("steps"), name="usage"),
            ),
            ui.field("error", invisible="not error"),
            ui.field("tool_calls"),
        ), create=False, edit=False, delete=False)  # fmt: skip

    @view(id="run_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("user_id"), ui.field("llm_id"), ui.field("purpose"),
            ui.filter("failed", "Failed", domain=[("outcome", "=", "error")]),
            ui.group_by("user_id"), ui.group_by("llm_id"), ui.group_by("outcome"),
        )  # fmt: skip


class AiBudget(models.Model):
    _name = "ai.budget"
    _description = "AI budget"
    _order = "company_id, user_id, id"

    name = fields.Char(compute="_compute_name", store=True)
    company_id = fields.Many2one("org.company", string="Company", required=True,
                                 ondelete="cascade", default=lambda self: self.env.company)  # fmt: skip
    user_id = fields.Many2one(
        "auth.user", string="User", ondelete="cascade",
        help="Empty: the budget covers every user of the company together.",
    )  # fmt: skip
    period = fields.Selection([("day", "Per day"), ("month", "Per month")], required=True,
                              default="month")  # fmt: skip
    max_tokens = fields.Integer("Tokens", help="Most tokens in the period (0: no limit).")
    max_cost = fields.Float("Cost (USD)", digits=(12, 2),
                            help="Most US dollars in the period (0: no limit).")  # fmt: skip
    active = fields.Boolean(default=True)

    @api.depends("company_id", "user_id", "period")
    def _compute_name(self) -> None:
        for budget in self:
            who = budget.user_id.name or budget.company_id.name or ""
            budget.name = f"{who}, {'daily' if budget.period == 'day' else 'monthly'}"

    @api.constrains("max_tokens", "max_cost")
    def _check_limits(self) -> None:
        for budget in self:
            if (budget.max_tokens or 0) < 0 or (budget.max_cost or 0) < 0:
                raise UserError(_("Budget limits cannot be negative."))

    # ------------------------------------------------------------ checking
    @api.model
    @api.private
    def _check(self) -> None:
        """Raise a :class:`UserError` when a budget of the current user or company is used
        up (one query for the budgets, one for the month's usage)."""
        env = self.env
        uid, company = env.uid, env.company.id
        budgets = self.sudo().search(
            [("company_id", "=", company), "|", ("user_id", "=", False), ("user_id", "=", uid)]
        )
        budgets = budgets.filtered(lambda b: b.max_tokens or b.max_cost)
        if not budgets:
            return
        usage = self._usage(company, uid)
        for budget in budgets:
            scope = "mine" if budget.user_id else "all"
            tokens, cost = usage[budget.period, scope]
            over = (budget.max_tokens and tokens >= budget.max_tokens) or (
                budget.max_cost and cost >= budget.max_cost
            )
            if not over:
                continue
            period = "today" if budget.period == "day" else "this month"
            used = (f"{tokens:,} of {budget.max_tokens:,} tokens" if budget.max_tokens
                    and tokens >= budget.max_tokens else f"${cost:,.2f} of ${budget.max_cost:,.2f}")  # fmt: skip
            whose = "Your" if budget.user_id else f"{env.company.name}'s"
            raise UserError(
                _(
                    "{whose} AI budget for {period} is used up ({used}). Ask an AI manager to raise it, or try again {period2}.",
                    whose=whose,
                    period=period,
                    used=used,
                    period2="tomorrow" if budget.period == "day" else "next month",
                )
            )

    @api.model
    @api.private
    def _usage(self, company: int, uid: int) -> dict[tuple[str, str], tuple[int, float]]:
        """Tokens and cost of the company's runs (``all``) and the user's (``mine``) since the
        start of the day and of the month (UTC)."""
        runs = self.env["ai.run"]
        runs.flush_model(["date", "user_id", "company_id", "tokens", "cost"])
        now = fields.Datetime.now()
        day = datetime(now.year, now.month, now.day)
        month = datetime(now.year, now.month, 1)
        table = runs._sa_table
        today = table.c.date >= day
        stmt = (
            sa.select(
                table.c.user_id,
                sa.func.sum(sa.case((today, table.c.tokens), else_=0)),
                sa.func.sum(table.c.tokens),
                sa.func.sum(sa.case((today, table.c.cost), else_=0.0)),
                sa.func.sum(table.c.cost),
            )
            .where(table.c.company_id == company, table.c.date >= month)
            .group_by(table.c.user_id)
        )
        totals = {key: [0, 0.0] for key in
                  [("day", "mine"), ("day", "all"), ("month", "mine"), ("month", "all")]}  # fmt: skip
        for row in self.env.cr.execute(stmt).all():
            user_id, day_tokens, month_tokens, day_cost, month_cost = tuple(row)
            scopes = ("all", "mine") if user_id == uid else ("all",)
            for scope in scopes:
                totals["day", scope][0] += int(day_tokens or 0)
                totals["month", scope][0] += int(month_tokens or 0)
                totals["day", scope][1] += float(day_cost or 0)
                totals["month", scope][1] += float(month_cost or 0)
        return {key: (int(value[0]), float(value[1])) for key, value in totals.items()}

    @view(id="budget_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("company_id"), ui.field("user_id"), ui.field("period"),
                       ui.field("max_tokens"), ui.field("max_cost"), ui.field("active"))  # fmt: skip

    @view(id="budget_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(ui.group(
            ui.group(ui.field("company_id"), ui.field("user_id"), ui.field("period"),
                     name="scope"),
            ui.group(ui.field("max_tokens"), ui.field("max_cost"), ui.field("active"),
                     name="limits"),
        )))  # fmt: skip
