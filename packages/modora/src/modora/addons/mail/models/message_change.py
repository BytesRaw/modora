# SPDX-License-Identifier: Apache-2.0
"""Changes of tracked fields (``tracking=True``), one row per field of a tracking message.

Values are kept typed, in the column of their kind, so the history stays searchable
(``[("field_name", "=", "state"), ("new_char", "=", "won")]``) and sortable; labels (the
field's, a selection value's) are looked up when the change is shown, in the reader's language.
A Many2one keeps the record's id and its display name at the time of the change.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from modora.orm import api, fields, models
from modora.orm.fields import SOURCE_LANG

KINDS = {
    "char": "char", "text": "char", "html": "char", "selection": "char",
    "integer": "integer", "boolean": "integer", "many2one": "integer",
    "float": "float", "monetary": "float",
    "date": "datetime", "datetime": "datetime",
}  # fmt: skip
"""Field type → the value columns (``old_<kind>``, ``new_<kind>``) holding its values."""


class MailMessageChange(models.Model):
    _name = "mail.message.change"
    _description = "Tracked change"
    _order = "id"
    _log_access = False
    _rec_name = "field_name"

    message_id = fields.Many2one("mail.message", string="Message", required=True,
                                 ondelete="cascade", index=True)  # fmt: skip
    res_model = fields.Char(string="Model", required=True)
    res_id = fields.Integer(string="Record", required=True)
    field_name = fields.Char(string="Field", required=True)
    field_type = fields.Char(string="Type", required=True)
    old_char = fields.Char(string="Old text")
    new_char = fields.Char(string="New text")
    old_integer = fields.Integer(string="Old number")
    new_integer = fields.Integer(string="New number")
    old_float = fields.Float(string="Old amount")
    new_float = fields.Float(string="New amount")
    old_datetime = fields.Datetime(string="Old date")
    new_datetime = fields.Datetime(string="New date")

    _record_idx = models.Index("res_model", "res_id", "field_name")

    @api.private
    def _value(self, side: str) -> Any:
        """The ``old`` or ``new`` value as JSON: a Many2one is ``[id, name]`` (or ``None``)."""
        self.ensure_one()
        kind = KINDS.get(self.field_type, "char")
        if self.field_type == "many2one":
            id_ = self[f"{side}_integer"]
            return [id_, self[f"{side}_char"] or ""] if id_ else None
        if self.field_type == "boolean":
            return bool(self[f"{side}_integer"])
        value = self[f"{side}_{kind}"]
        if self.field_type == "date":
            return value.date().isoformat() if value else None
        if isinstance(value, datetime):
            return value.isoformat(sep=" ")
        if kind == "char":
            return value if value is not None else None
        return value


def change_values(field: Any, old: Any, new: Any, names: dict[int, str]) -> dict[str, Any]:
    """The value columns of a change of ``field`` from ``old`` to ``new`` (cache format);
    ``names`` gives the display names of Many2one ids."""
    kind = KINDS.get(field.type, "char")
    values: dict[str, Any] = {}
    for side, value in (("old", old), ("new", new)):
        if field.type == "many2one":
            values[f"{side}_integer"] = value or 0
            values[f"{side}_char"] = names.get(value) if value else False
        elif field.type == "boolean":
            values[f"{side}_integer"] = int(bool(value))
        elif kind == "datetime":
            if isinstance(value, date) and not isinstance(value, datetime):
                value = datetime(value.year, value.month, value.day)
            values[f"{side}_datetime"] = value or False
        elif kind == "char":
            if isinstance(value, dict):  # translated text: its source
                value = value.get(SOURCE_LANG, next(iter(value.values()), None))
            values[f"{side}_char"] = value if value is not None else False
        else:
            values[f"{side}_{kind}"] = value or 0
    return values
