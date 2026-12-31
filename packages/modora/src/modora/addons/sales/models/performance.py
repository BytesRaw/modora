# SPDX-License-Identifier: Apache-2.0
"""What was sold beside what should be, by month, person and team."""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa

from modora import ui, view
from modora.orm import fields, models

ZERO = sa.cast(sa.literal_column("0"), sa.Float)


class SalesPerformance(models.QueryModel):
    """The confirmed orders and the months of targets, one row each."""

    _name = "sales.performance"
    _description = "Sales and targets"
    _order = "date desc, id desc"

    date = fields.Date(string="Month")
    user_id = fields.Many2one("auth.user", string="Salesperson")
    team_id = fields.Many2one("org.team", string="Team")
    company_id = fields.Many2one("org.company", string="Company")
    revenue = fields.Float(string="Sold", digits=(16, 2))
    target = fields.Float(digits=(16, 2), help="Of the salespeople.")
    team_target = fields.Float(digits=(16, 2))

    @classmethod
    def _query(cls, tables: Any) -> Any:
        order, target = tables["sales.order"], tables["sales.target.month"]

        def rows(table: Any, part: int, day: Any, revenue: Any, own: Any, team: Any) -> Any:
            return sa.select(
                (sa.cast(table.c.id, sa.BigInteger) * 2 + part).label("id"),
                day.label("date"), table.c.user_id.label("user_id"),
                table.c.team_id.label("team_id"), table.c.company_id.label("company_id"),
                sa.cast(revenue, sa.Float).label("revenue"),
                sa.cast(own, sa.Float).label("target"),
                sa.cast(team, sa.Float).label("team_target"),
            )  # fmt: skip

        of_person = target.c.user_id.is_not(None)
        return sa.union_all(
            rows(order, 0, order.c.date_confirmed, order.c.revenue, ZERO, ZERO).where(
                order.c.state == "confirmed"
            ),
            rows(target, 1, target.c.date, ZERO, sa.case((of_person, target.c.amount), else_=ZERO),
                 sa.case((of_person, ZERO), else_=target.c.amount)),
        )  # fmt: skip

    @view(id="performance_pivot", type="pivot")
    def _view_pivot(self) -> Any:
        return ui.pivot(
            ui.field("team_id"), ui.field("user_id"),
            ui.field("date", role="column", interval="month"),
            ui.field("revenue", role="measure"), ui.field("target", role="measure"),
        )  # fmt: skip

    @view(id="performance_graph", type="graph")
    def _view_graph(self) -> Any:
        return ui.graph(ui.field("date", interval="month"), ui.field("revenue", role="measure"),
                        ui.field("target", role="measure"))  # fmt: skip

    @view(id="performance_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("user_id"), ui.field("team_id"), ui.field("date"),
            ui.filter("mine", "Mine", domain="[('user_id', '=', uid)]"),
            ui.group_by("date"), ui.group_by("user_id"), ui.group_by("team_id"),
        )  # fmt: skip
