# SPDX-License-Identifier: Apache-2.0
"""External ids: stable ``module.name`` references to records (used by data files)."""

from __future__ import annotations

from modora.orm import fields, models


class SysExternalId(models.Model):
    _name = "sys.external_id"
    _description = "External Identifier"
    _order = "module, name, id"
    _rec_name = "name"

    module = fields.Char(required=True)
    name = fields.Char(required=True)
    model = fields.Char(required=True)
    res_id = fields.Integer(required=True, index=True)
    noupdate = fields.Boolean()

    _module_name_unique = models.UniqueIndex(
        "module", "name", message="External ids must be unique per module."
    )
    _model_res_index = models.Index("model", "res_id")
