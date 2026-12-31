# SPDX-License-Identifier: Apache-2.0
"""Units of measure. A unit is a number of its base unit (a dozen is 12 pieces), so units with
the same base convert into each other, and others do not."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from modora import _, ui, view
from modora.exceptions import UserError, ValidationError
from modora.orm import api, fields, models
from modora.tools import amounts


class CatalogUnit(models.Model):
    _name = "catalog.unit"
    _description = "Unit"
    _custom_fields = True
    _order = "sequence, id"

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    code = fields.Char(size=3, help="Of the UN list (Recommendation 20), as electronic invoices "
                                    "name units: C62, KGM, HUR.")  # fmt: skip
    base_id = fields.Many2one("catalog.unit", string="Base unit", ondelete="restrict", index=True,
                              help="Empty: this is a base unit itself.")  # fmt: skip
    factor = fields.Float(default=1.0, digits=(24, 12), required=True,
                          help="How many base units it is: 12 for a dozen.")  # fmt: skip
    decimals = fields.Integer(default=2, help="Of quantities in this unit: 0 for pieces.")
    active = fields.Boolean(default=True)

    _factor_positive = models.Constraint("factor > 0", "A unit is more than nothing.")
    _decimals_range = models.Constraint(
        "decimals >= 0 AND decimals <= 6", "Quantities have 0 to 6 decimals."
    )

    @api.constrains("base_id", "factor")
    def _check_base(self) -> None:
        for unit in self:
            if unit.base_id and (unit.base_id == unit or unit.base_id.base_id):
                raise ValidationError(_("The base of %s must be a base unit.", unit.name))
            if not unit.base_id and unit.factor != 1:
                raise ValidationError(_("%s has no base unit: its factor is 1.", unit.name))
        if self.search([("base_id.base_id", "!=", False)], limit=1):
            raise ValidationError(_("A unit that others are based on is a base unit."))

    @api.private
    def _root(self) -> Any:
        return self.base_id or self

    @api.private
    def _ratio(self, to_unit: Any) -> Decimal:
        """How many of ``to_unit`` one of this unit is."""
        if self == to_unit or not self or not to_unit:
            return Decimal(1)
        if self._root() != to_unit._root():
            raise UserError(
                _("{unit} cannot be converted into {other}.",
                  unit=self.name, other=to_unit.name)
            )  # fmt: skip
        return amounts.exact(self.factor) / amounts.exact(to_unit.factor)

    @api.private
    def _convert(self, quantity: float, to_unit: Any) -> float:
        """``quantity`` in this unit as one in ``to_unit``, with the decimals of that unit."""
        step = Decimal(1).scaleb(-to_unit.decimals)
        return amounts.multiply(quantity, self._ratio(to_unit), step=step)

    @view(id="unit_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("sequence", widget="handle"), ui.field("name"), ui.field("base_id"),
            ui.field("factor"), ui.field("decimals"), ui.field("code"), ui.custom_fields(),
        )  # fmt: skip

    @view(id="unit_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(ui.group(
            ui.group(ui.field("name"), ui.field("base_id", domain="[('base_id', '=', False), ('id', '!=', id)]"),
                     ui.field("factor", invisible="not base_id"), name="main"),
            ui.group(ui.field("decimals"), ui.field("code"), ui.field("active"),
                     ui.custom_fields(), name="details"),
        )))  # fmt: skip

    @view(id="unit_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name"), ui.field("code"),
            ui.filter("archived", "Archived", domain=[("active", "=", False)]),
            ui.group_by("base_id"), ui.custom_fields(),
        )  # fmt: skip
