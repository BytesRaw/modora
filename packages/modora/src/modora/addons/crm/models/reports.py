# SPDX-License-Identifier: Apache-2.0
"""How the work goes: how far deals get, how long each stage takes and what is won, each a
query over the deals and their stage history. And the dashboard, the home of the app."""

from __future__ import annotations

from typing import Any, ClassVar

import sqlalchemy as sa

from modora import ui, view
from modora.orm import api, fields, models

MANY = 1_000_000
"""Stages and labels have smaller ids: ``deal * MANY + stage`` numbers the rows of a pair."""
DEAL = ("user_id", "team_id", "company_id", "pipeline_id", "source_id", "campaign_id")


class CrmDealFacts(models.AbstractModel):
    """What the reports say about the deal of a row."""

    _name = "crm.deal.facts"
    _description = "Deal of a report"

    deal_id = fields.Many2one("crm.deal", string="Deal")
    user_id = fields.Many2one("auth.user", string="Owner")
    team_id = fields.Many2one("org.team", string="Team")
    company_id = fields.Many2one("org.company", string="Company")
    pipeline_id = fields.Many2one("crm.pipeline", string="Pipeline")
    source_id = fields.Many2one("attribution.source", string="Source")
    campaign_id = fields.Many2one("attribution.campaign", string="Campaign")

    @api.model
    @api.private
    def _lanes_stage(self, domain: Any) -> Any:
        return self.env["crm.deal"]._lanes_stage(domain)


def _search(*more: Any) -> Any:
    names = ("user_id", "team_id", "pipeline_id", "source_id", "campaign_id")
    return ui.search(
        *(ui.field(name) for name in names), *more,
        ui.filter("mine", "Mine", domain="[('user_id', '=', uid)]"),
        *(ui.group_by(name) for name in names),
    )  # fmt: skip


def _of(deal: Any) -> list[Any]:
    return [deal.c.id.label("deal_id"), *(deal.c[name] for name in DEAL)]


class CrmFunnel(models.QueryModel):
    """A row for each stage a deal got to, those it jumped over included."""

    _name = "crm.funnel"
    _description = "Funnel"
    _inherit: ClassVar[list[str]] = ["crm.deal.facts"]
    _order = "stage_id, id"

    stage_id = fields.Many2one("crm.pipeline.stage", string="Stage", lanes="_lanes_stage")
    date = fields.Datetime(string="Opened on")
    value = fields.Float(digits=(16, 2))
    conversion = fields.Float(string="Went on (%)", digits=(5, 1),
                              help="Of the deals that left the stage, how many got to a later "
                              "one. Deals still in it do not count yet.")  # fmt: skip

    @classmethod
    def _query(cls, tables: Any) -> Any:
        deal, change = tables["crm.deal"], tables["crm.deal.stage_change"]
        stage, entered = tables["crm.pipeline.stage"], tables["crm.pipeline.stage"].alias("entered")
        rank = lambda s: sa.case((s.c.kind == "won", MANY), else_=s.c.sequence)  # noqa: E731
        reached = (
            sa.select(change.c.deal_id, entered.c.pipeline_id, sa.func.max(rank(entered)).label("top"))
            .select_from(change.join(entered, entered.c.id == change.c.to_stage_id))
            .where(entered.c.kind != "lost")
            .group_by(change.c.deal_id, entered.c.pipeline_id)
            .subquery("reached")
        )  # fmt: skip
        source = deal.join(reached, sa.and_(reached.c.deal_id == deal.c.id,
                                            reached.c.pipeline_id == deal.c.pipeline_id)).join(
            stage, sa.and_(stage.c.pipeline_id == deal.c.pipeline_id, stage.c.kind != "lost",
                           rank(stage) <= reached.c.top),
        )  # fmt: skip
        went_on = sa.case(
            (stage.c.kind == "won", None),
            (reached.c.top > rank(stage), 100.0),
            (deal.c.kind == "open", None),
            else_=0.0,
        )
        return sa.select(
            (sa.cast(deal.c.id, sa.BigInteger) * MANY + stage.c.id).label("id"), *_of(deal),
            stage.c.id.label("stage_id"), deal.c.date_open.label("date"), deal.c.value,
            sa.cast(went_on, sa.Float).label("conversion"),
        ).select_from(source)  # fmt: skip

    @view(id="funnel_graph", type="graph")
    def _view_graph(self) -> Any:
        return ui.graph(ui.field("stage_id"))

    @view(id="funnel_pivot", type="pivot")
    def _view_pivot(self) -> Any:
        return ui.pivot(ui.field("stage_id"),
                        ui.field("conversion", role="measure", aggregate="avg"),
                        ui.field("value", role="measure"))  # fmt: skip

    @view(id="funnel_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("deal_id"), ui.field("stage_id"), ui.field("user_id"),
                       ui.field("value"), ui.field("conversion"))  # fmt: skip

    @view(id="funnel_search", type="search")
    def _view_search(self) -> Any:
        return _search(ui.field("stage_id"), ui.field("date"), ui.group_by("stage_id"),
                       ui.group_by("date"))  # fmt: skip


class CrmStageTime(models.QueryModel):
    """A row for each stay of a deal in a stage that is over."""

    _name = "crm.stage_time"
    _description = "Time in stages"
    _inherit: ClassVar[list[str]] = ["crm.deal.facts"]
    _order = "date desc, id desc"

    stage_id = fields.Many2one("crm.pipeline.stage", string="Stage", lanes="_lanes_stage")
    date = fields.Datetime(string="Left on")
    days = fields.Float(digits=(16, 1))

    @classmethod
    def _query(cls, tables: Any) -> Any:
        deal, change = tables["crm.deal"], tables["crm.deal.stage_change"]
        return sa.select(
            change.c.id, *(column for column in _of(deal) if column.name != "pipeline_id"),
            change.c.pipeline_id, change.c.from_stage_id.label("stage_id"), change.c.date,
            change.c.days,
        ).select_from(change.join(deal, deal.c.id == change.c.deal_id)).where(
            change.c.from_stage_id.is_not(None)
        )  # fmt: skip

    @view(id="stage_time_graph", type="graph")
    def _view_graph(self) -> Any:
        return ui.graph(ui.field("stage_id"), ui.field("days", role="measure", aggregate="avg"))

    @view(id="stage_time_pivot", type="pivot")
    def _view_pivot(self) -> Any:
        return ui.pivot(ui.field("stage_id"), ui.field("days", role="measure", aggregate="avg"))

    @view(id="stage_time_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("deal_id"), ui.field("stage_id"), ui.field("days"),
                       ui.field("date"), ui.field("user_id"))  # fmt: skip

    @view(id="stage_time_search", type="search")
    def _view_search(self) -> Any:
        return _search(ui.field("stage_id"), ui.field("date"), ui.group_by("stage_id"),
                       ui.group_by("date"))  # fmt: skip


def _closed(deal: Any) -> list[Any]:
    """The columns of a closed deal."""
    won = deal.c.kind == "won"
    return [
        *_of(deal), deal.c.date_closed.label("date"), deal.c.close_reason_id,
        sa.cast(sa.case((won, 100.0), else_=0.0), sa.Float).label("rate"),
        sa.cast(sa.case((won, deal.c.value), else_=0.0), sa.Float).label("won_value"),
        sa.cast(sa.case((won, 0.0), else_=deal.c.value), sa.Float).label("lost_value"),
    ]  # fmt: skip


class CrmWinRate(models.QueryModel):
    """A row for each closed deal."""

    _name = "crm.win_rate"
    _description = "Win rate"
    _inherit: ClassVar[list[str]] = ["crm.deal.facts"]
    _order = "date desc, id desc"

    date = fields.Datetime(string="Closed on")
    close_reason_id = fields.Many2one("crm.close_reason", string="Reason")
    rate = fields.Float(string="Win rate (%)", digits=(5, 1))
    won_value = fields.Float(string="Won", digits=(16, 2))
    lost_value = fields.Float(string="Lost", digits=(16, 2))

    @classmethod
    def _query(cls, tables: Any) -> Any:
        deal = tables["crm.deal"]
        return sa.select(deal.c.id, *_closed(deal)).where(deal.c.kind.in_(["won", "lost"]))

    @view(id="win_rate_pivot", type="pivot")
    def _view_pivot(self) -> Any:
        return ui.pivot(ui.field("source_id"), ui.field("rate", role="measure", aggregate="avg"),
                        ui.field("won_value", role="measure"),
                        ui.field("lost_value", role="measure"))  # fmt: skip

    @view(id="win_rate_graph", type="graph")
    def _view_graph(self) -> Any:
        return ui.graph(ui.field("source_id"), ui.field("rate", role="measure", aggregate="avg"))

    @view(id="win_rate_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("date"), ui.field("deal_id"), ui.field("user_id"),
                       ui.field("close_reason_id"), ui.field("won_value", sum="Won"),
                       ui.field("lost_value", sum="Lost"))  # fmt: skip

    @view(id="win_rate_search", type="search")
    def _view_search(self) -> Any:
        return _search(ui.field("close_reason_id"), ui.field("date"),
                       ui.group_by("close_reason_id"), ui.group_by("date"))  # fmt: skip


class CrmLabelWinRate(models.QueryModel):
    """A row for each label of a closed deal: a deal counts once with each of its labels."""

    _name = "crm.label_win_rate"
    _description = "Win rate by label"
    _inherit: ClassVar[list[str]] = ["crm.deal.facts"]
    _order = "date desc, id desc"

    label_id = fields.Many2one("crm.deal.label", string="Label")
    date = fields.Datetime(string="Closed on")
    close_reason_id = fields.Many2one("crm.close_reason", string="Reason")
    rate = fields.Float(string="Win rate (%)", digits=(5, 1))
    won_value = fields.Float(string="Won", digits=(16, 2))
    lost_value = fields.Float(string="Lost", digits=(16, 2))

    @classmethod
    def _query(cls, tables: Any) -> Any:
        deal = tables["crm.deal"]
        labels = cls.pool["crm.deal"]._fields["label_ids"]
        links = deal.metadata.tables[labels.relation]
        label = links.c[labels.column2]
        return sa.select(
            (sa.cast(deal.c.id, sa.BigInteger) * MANY + label).label("id"),
            label.label("label_id"), *_closed(deal),
        ).select_from(deal.join(links, links.c[labels.column1] == deal.c.id)).where(
            deal.c.kind.in_(["won", "lost"])
        )  # fmt: skip

    @view(id="label_win_rate_pivot", type="pivot")
    def _view_pivot(self) -> Any:
        return ui.pivot(ui.field("label_id"), ui.field("rate", role="measure", aggregate="avg"),
                        ui.field("won_value", role="measure"),
                        ui.field("lost_value", role="measure"))  # fmt: skip

    @view(id="label_win_rate_graph", type="graph")
    def _view_graph(self) -> Any:
        return ui.graph(ui.field("label_id"), ui.field("rate", role="measure", aggregate="avg"))

    @view(id="label_win_rate_search", type="search")
    def _view_search(self) -> Any:
        return _search(ui.field("label_id"), ui.field("date"), ui.group_by("label_id"),
                       ui.group_by("close_reason_id"), ui.group_by("date"))  # fmt: skip


class CrmDealReports(models.Model):
    _inherit = "crm.deal"

    @view(id="deal_dashboard", type="dashboard")
    def _view_dashboard(self) -> Any:
        is_open, won = [("kind", "=", "open")], [("kind", "=", "won")]
        return ui.dashboard(
            ui.kpi("Won this month", measure="value", domain=won, date="date_closed"),
            ui.kpi("Win rate this quarter (%)", model="crm.win_rate", measure="rate",
                   aggregate="avg", date="date", period="quarter"),
            ui.kpi("Weighted pipeline", measure="weighted_value", domain=is_open),
            ui.kpi("Answers late", domain=[("is_response_late", "=", True)], good="down"),
            ui.kpi("Stale deals", domain=[("is_stale", "=", True)], good="down"),
            ui.tile("Forecast", ui.graph(
                ui.field("date"), ui.field("weighted", role="measure"),
                ui.field("commit", role="measure"), ui.field("target", role="measure"),
            ), model="crm.forecast", domain=[("is_current", "=", True)], width=2,
                action="crm.action_forecast"),
            ui.tile("Pipeline created", ui.graph(
                ui.field("date_open"), ui.field("value", role="measure"),
            ), date="date_open", last="6 months", width=2),
            ui.tile("How far deals get", ui.graph(ui.field("stage_id")),
                    model="crm.funnel", date="date", last="12 months", width=2,
                    action="crm.action_funnel"),
            ui.tile("Win rate by source", ui.graph(
                ui.field("source_id"), ui.field("rate", role="measure", aggregate="avg"),
            ), model="crm.win_rate", date="date", last="12 months", width=2,
                action="crm.action_win_rate"),
            ui.tile("Largest open deals", ui.list(
                ui.field("name"), ui.field("stage_id"), ui.field("expected_close"),
                ui.field("value"), limit=5, default_order="value desc",
            ), domain=is_open, width=4),
        )  # fmt: skip
