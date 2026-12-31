# SPDX-License-Identifier: Apache-2.0
"""What is going to be won when, beside what should be, and what was thought a week ago.

A deal counts in the period it was won in or is expected to close in (``forecast_date``). The
measures of :class:`CrmForecast` add up from sure to hopeful: closed, commit (with the closed
deals), best case (with both), pipeline (all of them); weighted is each deal's value times its
probability. Targets and the snapshot of a week ago are rows of the same query.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import sqlalchemy as sa

from modora import ui, view
from modora.addons.locale.models.org_target import add_months, period_start
from modora.db.functions import date_trunc
from modora.orm import api, fields, models
from modora.tools.timezones import to_local, zone

from .stage import FORECAST, SEEN_BY

WEEK = 6
"""Days after which a snapshot is the one to compare with: those of Mondays are a week old, or
up to twelve days, whatever the day."""


class CrmTarget(models.Model):
    _name = "crm.target"
    _inherit = "org.target.mixin"
    _description = "Target"
    _custom_fields = True

    month_ids = fields.One2many("crm.target.month", "target_id", string="Months", readonly=True)

    @view(id="target_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("date_start"), ui.field("period"), ui.field("team_id"),
                       ui.field("user_id", widget="many2one_avatar"),
                       ui.field("amount", sum="Total"), ui.custom_fields())  # fmt: skip

    @view(id="target_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(
            ui.group(
                ui.group(ui.field("user_id", widget="many2one_avatar"), ui.field("team_id"),
                         ui.field("company_id"), ui.custom_fields(), name="whose"),
                ui.group(ui.field("period"), ui.field("date_start"), ui.field("amount"),
                         name="what"),
            ),
            ui.notebook(ui.page("Months", ui.field("month_ids", ui.list(
                ui.field("date"), ui.field("amount", sum="Total"), ui.custom_fields(), editable="bottom",
            ), nolabel=True), name="months")),
        ))  # fmt: skip

    @view(id="target_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(ui.field("user_id"), ui.field("team_id"), ui.group_by("team_id"),
                         ui.group_by("user_id"), ui.group_by("date_start"), ui.custom_fields())  # fmt: skip


class CrmTargetMonth(models.Model):
    _name = "crm.target.month"
    _inherit = "org.target.month.mixin"
    _description = "Month of a target"
    _custom_fields = True

    target_id = fields.Many2one("crm.target", string="Target", required=True, ondelete="cascade",
                                index=True)  # fmt: skip


class CrmForecastSnapshot(models.Model):
    """The forecast as it stood on a day, added up by month."""

    _name = "crm.forecast_snapshot"
    _description = "Forecast of a week"
    _order = "date desc, month, id"
    _log_access = False
    _follow_changes = False

    date = fields.Date(string="As of", required=True, index=True)
    compare_from = fields.Date(required=True)
    month = fields.Date(string="Closing in", required=True)
    user_id = fields.Many2one("auth.user", string="Owner", ondelete="set null")
    team_id = fields.Many2one("org.team", string="Team", ondelete="set null")
    pipeline_id = fields.Many2one("crm.pipeline", string="Pipeline", ondelete="cascade")
    company_id = fields.Many2one("org.company", string="Company", ondelete="cascade")
    forecast_category = fields.Selection(FORECAST, string="Forecast")
    deal_count = fields.Integer(string="Deals")
    value = fields.Float(digits=(16, 2))
    weighted = fields.Float(digits=(16, 2))

    @api.model
    @api.private
    def _cron_take(self, day: date | None = None) -> int:
        """Keep today's forecast from the quarter before this one on: one ``INSERT … SELECT``.
        Taken twice on a day, the second replaces the first. Returns the number of rows."""
        today = day or fields.Date.today(self)
        self.env.flush_all()
        deal, table = self.env["crm.deal"]._sa_table, self._sa_table
        month = date_trunc("month", deal.c.forecast_date)
        groups = [deal.c.user_id, deal.c.team_id, deal.c.pipeline_id, deal.c.company_id,
                  deal.c.forecast_category]  # fmt: skip
        rows = sa.select(
            sa.bindparam("d", today, sa.Date), sa.bindparam("c", today + timedelta(days=WEEK),
                                                            sa.Date),
            month, *groups, sa.func.count(), sa.func.sum(deal.c.value),
            sa.func.sum(deal.c.weighted_value),
        ).where(
            deal.c.forecast_date >= add_months(period_start(today, "quarter"), -3),
            deal.c.active.is_(True),
        ).group_by(month, *groups)  # fmt: skip
        self.env.cr.execute(sa.delete(table).where(table.c.date == today))
        names = ["date", "compare_from", "month", "user_id", "team_id", "pipeline_id",
                 "company_id", "forecast_category", "deal_count", "value", "weighted"]  # fmt: skip
        self.env.cr.execute(sa.insert(table).from_select(names, rows))
        self.env.invalidate_all()
        return self.search_count([("date", "=", today)])

    @view(id="forecast_snapshot_graph", type="graph")
    def _view_graph(self) -> Any:
        return ui.graph(ui.field("date", interval="week"), ui.field("month"),
                        ui.field("weighted", role="measure"), type="line",
                        stacked=False)  # fmt: skip

    @view(id="forecast_snapshot_pivot", type="pivot")
    def _view_pivot(self) -> Any:
        return ui.pivot(ui.field("month"), ui.field("date", role="column", interval="week"),
                        ui.field("weighted", role="measure"))  # fmt: skip

    @view(id="forecast_snapshot_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(ui.field("user_id"), ui.field("team_id"), ui.field("pipeline_id"),
                         ui.field("date"), ui.field("month"), ui.group_by("user_id"),
                         ui.group_by("team_id"), ui.group_by("forecast_category"))  # fmt: skip


class CrmDealForecast(models.Model):
    _inherit = "crm.deal"

    forecast_date = fields.Date(string="Counts on", compute="_compute_forecast_date", store=True,
                                help="The day it was won, or is expected to be.")  # fmt: skip
    _forecast_idx = models.Index("forecast_date", *SEEN_BY, "forecast_category", "value",
                                 "weighted_value", where="active IS TRUE")  # fmt: skip

    @api.depends("kind", "expected_close", "date_closed")
    def _compute_forecast_date(self) -> None:
        for deal in self:
            if deal.kind == "won" and deal.date_closed:
                # the day where its owner is, whoever closes it or has it computed again
                tz = deal.user_id.sudo().tz
                here = zone(tz) if tz else self.env.zone
                deal.forecast_date = to_local(deal.date_closed, here).date()
            else:
                deal.forecast_date = deal.expected_close if deal.kind == "open" else False


class CrmForecast(models.QueryModel):
    _name = "crm.forecast"
    _description = "Forecast"
    _order = "date, id"

    deal_id = fields.Many2one("crm.deal", string="Deal")
    date = fields.Date(string="Closing in")
    user_id = fields.Many2one("auth.user", string="Owner")
    team_id = fields.Many2one("org.team", string="Team")
    pipeline_id = fields.Many2one("crm.pipeline", string="Pipeline")
    company_id = fields.Many2one("org.company", string="Company")
    forecast_category = fields.Selection(FORECAST, string="Forecast")
    closed = fields.Float(digits=(16, 2), help="What is won.")
    commit = fields.Float(digits=(16, 2), help="What is won or as good as won.")
    best = fields.Float(string="Best case", digits=(16, 2), help="The commit, and what may come.")
    value = fields.Float(string="Pipeline", digits=(16, 2), help="All of it.")
    weighted = fields.Float(digits=(16, 2), help="Each deal's value times its probability.")
    target = fields.Float(digits=(16, 2), help="Of the salespeople.")
    team_target = fields.Float(digits=(16, 2))
    last_weighted = fields.Float(string="Weighted last week", digits=(16, 2))
    last_commit = fields.Float(string="Commit last week", digits=(16, 2))
    is_current = fields.Boolean(string="From this quarter on", compute="_compute_is_current",
                                search="_search_is_current")  # fmt: skip

    def _compute_is_current(self) -> None:
        start = period_start(fields.Date.today(self), "quarter")
        for row in self:
            row.is_current = bool(row.date and row.date >= start)

    def _search_is_current(self, operator: str, value: Any) -> list[Any]:
        if operator != "=" or not value:
            raise ValueError("is_current: only = True is supported")
        return [("date", ">=", period_start(fields.Date.today(self), "quarter"))]

    @classmethod
    def _query(cls, tables: Any) -> Any:
        deal, target = tables["crm.deal"], tables["crm.target.month"]
        past, all_past = tables["crm.forecast_snapshot"], tables["crm.forecast_snapshot"].alias()
        last = (
            sa.select(sa.func.max(all_past.c.date))
            .where(all_past.c.compare_from <= sa.func.current_date())
            .scalar_subquery()
        )

        def up_to(table: Any, amount: Any, *categories: str) -> Any:
            return sa.case((table.c.forecast_category.in_(categories), amount), else_=ZERO)

        def rows(table: Any, kind: int, **given: Any) -> Any:
            """One part of the union: what is not ``given`` is the column, or nothing."""
            columns: list[Any] = [
                (sa.cast(table.c.id, sa.BigInteger) * len(PARTS) + kind).label("id")
            ]
            for name, field in cls._fields.items():
                if not field.column or name == "id":
                    continue
                if name in given:
                    value = given[name]
                elif field.type == "float":
                    value = ZERO
                else:
                    value = table.c[name] if name in table.c else sa.cast(sa.null(), field.sa_type())  # fmt: skip
                columns.append(value.label(name))
            return sa.select(*columns)

        return sa.union_all(
            rows(
                deal, 0, deal_id=deal.c.id, date=deal.c.forecast_date,
                closed=up_to(deal, deal.c.value, "closed"),
                commit=up_to(deal, deal.c.value, "closed", "commit"),
                best=up_to(deal, deal.c.value, "closed", "commit", "best"),
                value=deal.c.value, weighted=deal.c.weighted_value,
            ).where(deal.c.forecast_date.is_not(None), deal.c.active.is_(True)),
            rows(
                target, 1,
                target=sa.case((target.c.user_id.is_not(None), target.c.amount), else_=ZERO),
                team_target=sa.case((target.c.user_id.is_(None), target.c.amount), else_=ZERO),
            ),
            rows(
                past, 2, date=past.c.month, last_weighted=past.c.weighted, value=ZERO,
                weighted=ZERO, last_commit=up_to(past, past.c.value, "closed", "commit"),
            ).where(past.c.date == last),
        )  # fmt: skip

    @view(id="forecast_graph", type="graph")
    def _view_graph(self) -> Any:
        return ui.graph(ui.field("date"), ui.field("weighted", role="measure"),
                        ui.field("commit", role="measure"),
                        ui.field("target", role="measure"))  # fmt: skip

    @view(id="forecast_pivot", type="pivot")
    def _view_pivot(self) -> Any:
        return ui.pivot(
            ui.field("date"), *(ui.field(name, role="measure") for name in (
                "closed", "commit", "best", "weighted", "last_weighted", "target",
            )),
        )  # fmt: skip

    @view(id="forecast_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("date"), ui.field("deal_id"), ui.field("user_id"),
            ui.field("forecast_category"), ui.field("value", sum="Pipeline"),
            ui.field("weighted", sum="Weighted"), ui.field("last_weighted", sum="Last week"),
            ui.field("target", sum="Target"),
        )  # fmt: skip

    @view(id="forecast_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("user_id"), ui.field("team_id"), ui.field("pipeline_id"),
            ui.field("forecast_category"), ui.field("date"),
            ui.filter("current", "From this quarter on", domain=[("is_current", "=", True)]),
            ui.filter("mine", "Mine", domain="[('user_id', '=', uid)]"),
            ui.group_by("date"), ui.group_by("user_id"), ui.group_by("team_id"),
            ui.group_by("forecast_category"), ui.group_by("pipeline_id"),
        )  # fmt: skip


ZERO = sa.cast(sa.literal_column("0"), sa.Float)
PARTS = ("deals", "targets", "last week")
