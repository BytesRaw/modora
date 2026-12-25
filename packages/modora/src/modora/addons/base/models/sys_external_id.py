# SPDX-License-Identifier: Apache-2.0
"""External ids: stable ``module.name`` references to records (used by data files)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from modora import ui, view
from modora.orm import api, fields, models

_NAMING = frozenset({"module", "name", "model", "res_id"})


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

    # groups are found by external id in the access snapshot: it must reload
    def create(self, vals_list: Any) -> Any:
        records = super().create(vals_list)
        records._groups_renamed()
        return records

    def write(self, vals: Mapping[str, Any]) -> bool:
        if _NAMING.isdisjoint(vals):
            return super().write(vals)
        self._groups_renamed()
        result = super().write(vals)
        self._groups_renamed()
        return result

    def unlink(self) -> bool:
        named = self._groups_renamed()
        result = super().unlink()
        if named:
            self.env["sys.access"]._access_changed()
        return result

    @api.private
    def _groups_renamed(self) -> bool:
        """Whether some of these name a group; the access rules are then read afresh."""
        named = any(xid.model == "auth.group" for xid in self.sudo())
        if named:
            self.env["sys.access"]._access_changed()
        return named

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
