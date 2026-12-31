# SPDX-License-Identifier: Apache-2.0
"""What people and teams should sell."""

from __future__ import annotations

from typing import Any

from modora import ui, view
from modora.orm import fields, models


class SalesTarget(models.Model):
    _name = "sales.target"
    _inherit = "org.target.mixin"
    _description = "Sales target"
    _custom_fields = True

    month_ids = fields.One2many("sales.target.month", "target_id", string="Months", readonly=True)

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
                ui.field("date"), ui.field("amount", sum="Total"),
            ), nolabel=True), name="months")),
        ))  # fmt: skip

    @view(id="target_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(ui.field("user_id"), ui.field("team_id"), ui.custom_fields(),
                         ui.group_by("team_id"), ui.group_by("user_id"),
                         ui.group_by("date_start"))  # fmt: skip


class SalesTargetMonth(models.Model):
    _name = "sales.target.month"
    _inherit = "org.target.month.mixin"
    _description = "Month of a sales target"

    target_id = fields.Many2one("sales.target", string="Target", required=True, index=True,
                                ondelete="cascade")  # fmt: skip
