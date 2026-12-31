# SPDX-License-Identifier: Apache-2.0
"""Targets of salespeople and teams, whatever they are measured by (deals won, orders)."""

from __future__ import annotations

from datetime import date
from typing import Any

from modora import _
from modora.exceptions import ValidationError
from modora.orm import api, fields, models
from modora.tools import amounts

PERIODS = [("month", "Month"), ("quarter", "Quarter"), ("year", "Year")]
MONTHS = {"month": 1, "quarter": 3, "year": 12}


class OrgTargetMixin(models.AbstractModel):
    """What somebody or a team should bring in a month, a quarter or a year. An app inherits it
    beside a model of :class:`OrgTargetMonthMixin`, which ``month_ids`` names."""

    _name = "org.target.mixin"
    _description = "Target"
    _order = "date_start desc, team_id, user_id, id"

    user_id = fields.Many2one("auth.user", string="Salesperson", ondelete="cascade", index=True,
                              help="Empty: the target is the whole team's.")  # fmt: skip
    team_id = fields.Many2one("org.team", string="Team", ondelete="cascade", index=True)
    company_id = fields.Many2one("org.company", string="Company", required=True, index=True,
                                 default=lambda self: self.env.company.id,
                                 ondelete="cascade")  # fmt: skip
    company_currency_id = fields.Many2one(related="company_id.currency_id")
    period = fields.Selection(PERIODS, default="month", required=True)
    date_start = fields.Date(string="From", required=True,
                             default=lambda self: period_start(fields.Date.today(self), "month"),
                             help="A day of the period.")  # fmt: skip
    amount = fields.Monetary(string="Target", currency_field="company_currency_id", required=True)

    _whose = models.Constraint("user_id IS NOT NULL OR team_id IS NOT NULL",
                               "A target is somebody's or a team's.")  # fmt: skip
    _amount_positive = models.Constraint("amount >= 0", "A target cannot be negative.")

    def _compute_display_name(self) -> None:
        for target in self:
            who = target.user_id.name or target.team_id.name
            target.display_name = f"{who}: {target.date_start or ''}"

    def create(self, vals_list: Any) -> Any:
        rows = [dict(row) for row in ([vals_list] if isinstance(vals_list, dict) else vals_list)]
        targets = super().create(rows)
        targets._spread()
        return targets

    def write(self, vals: Any) -> bool:
        result = super().write(vals)
        self._spread()
        return result

    @api.private
    def _spread(self) -> None:
        """Share each target out over the months of its period."""
        months = self.env[self._fields["month_ids"].comodel_name].sudo()
        months.search([("target_id", "in", self.ids)]).unlink()
        rows = []
        for target in self:
            start, count = period_start(target.date_start, target.period), MONTHS[target.period]
            if target.date_start != start:
                super(OrgTargetMixin, target).write({"date_start": start})
            for i, share in enumerate(amounts.split(target.amount, [1] * count)):
                rows.append({
                    "target_id": target.id, "date": add_months(start, i), "amount": share,
                    "user_id": target.user_id.id, "team_id": target.team_id.id,
                    "company_id": target.company_id.id,
                })  # fmt: skip
        months.create(rows)
        self._check_twice(rows)

    @api.private
    def _check_twice(self, rows: list[dict[str, Any]]) -> None:
        """A month of somebody has one target: a year's and its months' would be counted twice."""
        if not rows:
            return
        found = self.env[self._fields["month_ids"].comodel_name].sudo().search(
            [("date", "in", sorted({row["date"] for row in rows})),
             ("company_id", "in", list({row["company_id"] for row in rows}))]
        )  # fmt: skip
        seen: dict[tuple[Any, ...], Any] = {}
        mine = set(self.ids)
        for month in found:
            whose = month.user_id.id or None
            # a person has one target in all, a team one of its own
            key = (month.company_id.id, whose, None if whose else month.team_id.id, month.date)
            other = seen.setdefault(key, month.target_id)
            if other != month.target_id and mine & {other.id, month.target_id.id}:
                raise ValidationError(_(
                    "%s has another target for %s.", month.user_id.name or month.team_id.name,
                    f"{month.date:%Y-%m}",
                ))  # fmt: skip


class OrgTargetMonthMixin(models.AbstractModel):
    """What a target asks of each month, written by the target."""

    _name = "org.target.month.mixin"
    _description = "Month of a target"
    _order = "date, id"
    _log_access = False

    date = fields.Date(string="Month", required=True, index=True)
    amount = fields.Float(digits=(16, 2))
    user_id = fields.Many2one("auth.user", string="Salesperson", ondelete="cascade")
    team_id = fields.Many2one("org.team", string="Team", ondelete="cascade")
    company_id = fields.Many2one("org.company", string="Company", ondelete="cascade")


def period_start(day: date, period: str) -> date:
    """The first day of the month, quarter or year of ``day``."""
    month = {"month": day.month, "quarter": (day.month - 1) // 3 * 3 + 1, "year": 1}[period]
    return date(day.year, month, 1)


def add_months(day: date, count: int) -> date:
    """The first day of the month ``count`` months after that of ``day``."""
    months = day.year * 12 + day.month - 1 + count
    return date(months // 12, months % 12 + 1, 1)
