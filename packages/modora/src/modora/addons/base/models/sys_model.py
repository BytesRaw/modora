# SPDX-License-Identifier: Apache-2.0
"""Models and fields of the registry, reflected in the database.

The module loader keeps ``sys.model`` and ``sys.model.field`` in sync with the registry after
every install, upgrade and uninstall. The rows record which module owns each table, column and
relation table, so the loader can drop what a removed model or field leaves behind.
"""

from __future__ import annotations

from modora.orm import api, fields, models


class SysModel(models.Model):
    _name = "sys.model"
    _description = "Model"
    _order = "name, id"

    name = fields.Char(required=True, help="Technical name, e.g. shop.order.")
    description = fields.Char()
    module = fields.Char(help="The module that defines the model.")
    modules = fields.Char(help="Every module that defines or extends the model, in load order.")
    table = fields.Char(help="Database table (empty for abstract models).")
    abstract = fields.Boolean()
    transient = fields.Boolean()
    field_ids = fields.One2many("sys.model.field", "model_id", string="Fields")

    _name_unique = models.UniqueIndex("name", message="Model names must be unique.")

    @api.private
    def _vacuum_transients(self) -> int:
        """Delete old records of every transient model (a scheduled action); returns how
        many."""
        registry = self.env.registry
        return sum(
            self.env[name]._transient_vacuum()
            for name, cls in registry.items()
            if cls._transient and not cls._abstract
        )


class SysModelField(models.Model):
    _name = "sys.model.field"
    _description = "Model Field"
    _order = "model, name, id"

    model_id = fields.Many2one("sys.model", required=True, ondelete="cascade", index=True)
    model = fields.Char(required=True, index=True)
    name = fields.Char(required=True)
    type = fields.Char(required=True)
    string = fields.Char()
    help = fields.Text()
    module = fields.Char(help="The module that added the field to the model.")
    required = fields.Boolean()
    readonly = fields.Boolean()
    store = fields.Boolean()
    index = fields.Boolean()
    computed = fields.Boolean()
    related = fields.Char()
    db_column = fields.Boolean(help="The field has its own column in the model's table.")
    relation = fields.Char(help="Comodel of a relational field.")
    inverse_name = fields.Char()
    relation_table = fields.Char()
    column1 = fields.Char()
    column2 = fields.Char()
    ondelete = fields.Char()
    groups = fields.Char()
    selection = fields.Json()

    _model_name_unique = models.UniqueIndex(
        "model", "name", message="A model cannot have two fields with the same name."
    )
