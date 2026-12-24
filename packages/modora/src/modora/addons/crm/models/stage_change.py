# SPDX-License-Identifier: Apache-2.0
"""The history of deals: one row per stage entered."""

from __future__ import annotations

from typing import Any

from modora import ui, view
from modora.orm import fields, models


class CrmDealStageChange(models.Model):
    _name = "crm.deal.stage_change"
    _description = "Stage change"
    _order = "date desc, id desc"
    _rec_name = "deal_id"
    _log_access = False
    _follow_changes = False

    deal_id = fields.Many2one("crm.deal", string="Deal", required=True, ondelete="cascade",
                              index=True)  # fmt: skip
    pipeline_id = fields.Many2one("crm.pipeline", string="Pipeline", required=True,
                                  ondelete="cascade", index=True)  # fmt: skip
    from_stage_id = fields.Many2one("crm.pipeline.stage", string="From", ondelete="restrict",
                                    index=True, help="Empty: the deal was made in the stage.")  # fmt: skip
    to_stage_id = fields.Many2one("crm.pipeline.stage", string="To", required=True,
                                  ondelete="restrict", index=True)  # fmt: skip
    user_id = fields.Many2one("auth.user", string="By", ondelete="set null")
    date = fields.Datetime(required=True, default=fields.Datetime.now, index=True)
    days = fields.Float(string="Days before", digits=(16, 2),
                        help="How long the deal was in the stage it left.")  # fmt: skip
    value = fields.Float(digits=(16, 2), help="What the deal was worth then, in the company's "
                         "currency.")  # fmt: skip

    @view(id="stage_change_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("date"), ui.field("deal_id"), ui.field("from_stage_id"),
            ui.field("to_stage_id"), ui.field("days"), ui.field("value"), ui.field("user_id"),
            create=False, delete=False,
        )  # fmt: skip

    @view(id="stage_change_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("deal_id"), ui.field("to_stage_id"), ui.field("user_id"),
            ui.group_by("pipeline_id"), ui.group_by("to_stage_id"), ui.group_by("user_id"),
            ui.group_by("date"),
        )  # fmt: skip
