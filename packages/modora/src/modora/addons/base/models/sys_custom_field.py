# SPDX-License-Identifier: Apache-2.0
"""Custom fields defined by administrators (PLAN P11.10, :mod:`modora.orm.custom_fields`).

A row adds a typed field to a model that opts in (``_custom_fields = True``); its values live
in the model's ``custom`` JSON column, so adding, changing or removing one runs no DDL and
rebuilds no registry: the transaction installs the new definitions in its registry at once,
and other processes do on their next request (a stamp bumped at commit). Marking a field
indexed creates an expression index on PostgreSQL. Deleting a field removes its values.
"""

from __future__ import annotations

import re
from typing import Any

import sqlalchemy as sa

from modora import _, ui, view
from modora.exceptions import ValidationError
from modora.orm import api, fields, models
from modora.orm import custom_fields as cf

KINDS = [
    ("char", "Text"),
    ("number", "Number"),
    ("date", "Date"),
    ("boolean", "Yes/No"),
    ("selection", "Selection"),
    ("many2one", "Link to a record"),
]
_FIXED = ("model", "name", "field_type", "relation")


def _models(model: Any) -> list[tuple[str, str]]:
    """The models that take custom fields."""
    registry = model.env.registry
    return sorted(
        (name, cls._description or name)
        for name, cls in registry.models.items()
        if getattr(cls, "_custom_fields", False) and not cls._abstract
    )


def _relations(model: Any) -> list[tuple[str, str]]:
    """The models a custom many2one may link to."""
    registry = model.env.registry
    found = sorted(
        (name, cls._description or name)
        for name, cls in registry.models.items()
        if not cls._abstract and not cls._transient and not name.startswith(("sys.", "auth."))
    )
    return [*found, ("auth.user", "User")]


class SysCustomField(models.Model):
    _name = "sys.custom_field"
    _description = "Custom Field"
    _order = "model, sequence, id"
    _rec_name = "string"

    model = fields.Selection(_models, required=True, index=True,
                             default=lambda self: self._default_model())  # fmt: skip
    string = fields.Char("Label", required=True)
    name = fields.Char(
        "Technical name", help="custom_ followed by lowercase letters, digits and underscores; "
        "set from the label when empty. It cannot change later.",
    )  # fmt: skip
    field_type = fields.Selection(KINDS, string="Type", required=True, default="char")
    help = fields.Text("Tooltip")
    selection = fields.Text(
        "Options", help="Selection fields: one option per line, 'value: Label' or 'Label'."
    )
    relation = fields.Selection(_relations, string="Linked model")
    indexed = fields.Boolean(
        help="Faster filters and sorting on large tables (an index on PostgreSQL)."
    )
    sequence = fields.Integer(default=10)

    _name_unique = models.UniqueIndex(
        "model", "name", message="A model has one custom field of each name."
    )

    def _default_model(self) -> str | None:
        """The model *Add a field* was chosen on (a ``sys.model`` id in the context)."""
        chosen = self.env.context.get("field_of_model")
        if not isinstance(chosen, int):
            return None
        name = self.env["sys.model"].browse(chosen).exists().name
        return name if name in dict(_models(self)) else None

    @api.constrains("name", "field_type", "selection", "relation")
    def _check_definition(self) -> None:
        for row in self:
            if not cf.valid_name(row.name or ""):
                raise ValidationError(_("Custom field name {row!r}: use custom_ followed by lowercase letters, digits and underscores.", row=row.name))  # fmt: skip
            target = self.env.registry[row.model]
            existing = target._fields.get(row.name)
            if existing is not None and not existing.custom:
                raise ValidationError(
                    _("{model} already has a field {row}.", model=row.model, row=row.name)
                )
            if row.field_type == "selection" and not cf.parse_selection(row.selection or ""):
                raise ValidationError(_("Custom field {row}: give the options.", row=row.string))
            if row.field_type == "many2one" and row.relation not in self.env.registry:
                raise ValidationError(
                    _("Custom field {row}: choose the linked model.", row=row.string)
                )

    # ------------------------------------------------------------ changes
    @api.private
    def _name_for(self, label: str) -> str:
        """The technical name made from a label."""
        slug = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")
        if not slug[:1].isalpha():
            slug = f"field_{slug}".strip("_")  # a label in another script, or a number
        return f"{cf.PREFIX}{slug}"[:63]

    def create(self, vals_list: Any) -> Any:
        for vals in vals_list:
            if not vals.get("name") and vals.get("string"):
                vals["name"] = self._name_for(str(vals["string"]))
            if vals.get("field_type") != "many2one":
                vals["relation"] = False
        rows = super().create(vals_list)
        rows._changed(indexes=rows.filtered("indexed"))
        return rows

    def write(self, vals: Any) -> bool:
        fixed = [key for key in _FIXED if key in vals]
        if fixed:
            for row in self:
                if any(vals[key] != (row[key] or False) for key in fixed):
                    raise ValidationError(_("Custom field {row}: its model, name, type and linked model cannot change.", row=row.string))  # fmt: skip
        dropped = self.filtered("indexed") if vals.get("indexed") is False else self.browse()
        result = super().write(vals)
        added = self.filtered("indexed") if vals.get("indexed") else self.browse()
        self._changed(indexes=added, dropped=dropped)
        return result

    def unlink(self) -> bool:
        by_model: dict[str, list[str]] = {}
        for row in self:
            by_model.setdefault(row.model, []).append(row.name)
        indexed = [(row.model, row.name) for row in self if row.indexed]
        result = super().unlink()
        for model, names in by_model.items():
            if model in self.env.registry:
                self.env[model].flush_model()
                cf.strip_values(self.env[model], names)
        self._changed(dropped_names=indexed)
        return result

    @api.private
    def _changed(
        self,
        indexes: Any = None,
        dropped: Any = None,
        dropped_names: list[tuple[str, str]] | None = None,
    ) -> None:
        """Install the definitions in this registry now, and in every process after the
        commit; create or drop expression indexes."""
        env = self.env
        cr = env.cr
        self.flush_model()
        registry = env.registry
        cf.reload(registry, cr)
        names = list(dropped_names or [])
        names += [(row.model, row.name) for row in (dropped or self.browse())]
        for model_name, name in names:
            if model_name in registry:
                model = env[model_name]
                statement = cf.drop_index_statement(model, name)
                if statement:
                    cr.execute(sa.text(statement))
        for row in indexes or self.browse():
            model = env[row.model]
            field = model._fields.get(row.name)
            statement = cf.create_index_statement(model, field) if field else None
            if statement:
                cr.execute(sa.text(statement))
        if not cr.precommit.data.get("custom_fields.bump"):
            cr.precommit.data["custom_fields.bump"] = True
            cr.precommit.add(lambda: cf.bump_stamp(cr))

            def forget() -> None:
                registry.custom_stamp = None  # sync again from what the database has

            cr.postrollback.add(forget)

    # ------------------------------------------------------------ views
    @view(id="custom_field_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("model"), ui.field("string"), ui.field("name"), ui.field("field_type"),
            ui.field("indexed"),
        )  # fmt: skip

    @view(id="custom_field_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("model"), ui.field("string"), ui.field("field_type"),
                             ui.field("name", placeholder="Set from the label"), name="main"),
                    ui.group(ui.field("indexed"), ui.field("sequence"), ui.field("help"),
                             name="options"),
                ),
                ui.group(
                    ui.field("selection", invisible="field_type != 'selection'",
                             placeholder="high: High\nlow: Low"),
                    ui.field("relation", invisible="field_type != 'many2one'"),
                    name="values",
                ),
            )
        )  # fmt: skip

    @view(id="custom_field_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(ui.field("string"), ui.field("model"), ui.group_by("model"))
