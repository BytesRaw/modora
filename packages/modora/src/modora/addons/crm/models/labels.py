# SPDX-License-Identifier: Apache-2.0
"""Labels of deals, and the reasons they are won or lost for."""

from __future__ import annotations

from typing import Any

from modora import ui, view
from modora.orm import fields, models


class CrmDealLabel(models.Model):
    _name = "crm.deal.label"
    _description = "Deal label"
    _custom_fields = True
    _order = "name, id"

    name = fields.Char(required=True, translate=True)
    color = fields.Integer()

    @view(id="deal_label_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("name"), ui.field("color"), ui.custom_fields(), editable="bottom")


class CrmCloseReason(models.Model):
    _name = "crm.close_reason"
    _description = "Close reason"
    _custom_fields = True
    _order = "outcome desc, sequence, id"

    name = fields.Char(required=True, translate=True)
    outcome = fields.Selection([("won", "Won deals"), ("lost", "Lost deals")], string="For",
                               default="lost", required=True, index=True)  # fmt: skip
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)

    @view(id="close_reason_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("sequence", widget="handle"), ui.field("name"),
                       ui.field("outcome"), ui.field("active", widget="boolean"), ui.custom_fields(),
                       editable="bottom")  # fmt: skip

    @view(id="close_reason_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name"),
            ui.filter("won", "For won deals", domain=[("outcome", "=", "won")]),
            ui.filter("lost", "For lost deals", domain=[("outcome", "=", "lost")]),
            ui.separator(),
            ui.filter("archived", "Archived", domain=[("active", "=", False)]),
            ui.group_by("outcome"), ui.custom_fields(),
        )  # fmt: skip
