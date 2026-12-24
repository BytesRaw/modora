# SPDX-License-Identifier: Apache-2.0
"""External ids: stable ``module.name`` references to records (used by data files)."""

from __future__ import annotations

from typing import Any

from modora import ui, view
from modora.orm import api, fields, models


class SysExternalId(models.Model):
    _name = "sys.external_id"
    _description = "External Identifier"
    _order = "module, name, id"
    _rec_name = "name"

    module = fields.Char(required=True)
    name = fields.Char(required=True)
    model = fields.Char(required=True)
    res_id = fields.Integer("Record id", required=True, index=True)
    noupdate = fields.Boolean(
        "Kept on upgrade", help="Upgrading the module leaves the record as it is."
    )

    _module_name_unique = models.UniqueIndex(
        "module", "name", message="External ids must be unique per module."
    )
    _model_res_index = models.Index("model", "res_id")

    @api.readonly
    def action_open_record(self) -> dict[str, Any]:
        """Open the record the id names."""
        self.ensure_one()
        return self.env["sys.action"]._open_record(self.model, self.res_id)

    @view(id="external_id_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("module"), ui.field("name"), ui.field("model"), ui.field("res_id"),
            ui.field("noupdate"), create=False,
        )  # fmt: skip

    @view(id="external_id_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("action_open_record", string="Open the record")),
            ui.sheet(
                ui.group(
                    ui.group(ui.field("module"), ui.field("name"), ui.field("noupdate"),
                             name="main"),
                    ui.group(ui.field("model"), ui.field("res_id"), name="record"),
                ),
            ),
            create=False,
        )  # fmt: skip

    @view(id="external_id_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name"), ui.field("module"), ui.field("model"),
            ui.group_by("module"), ui.group_by("model"),
        )  # fmt: skip
