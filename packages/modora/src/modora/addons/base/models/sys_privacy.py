# SPDX-License-Identifier: Apache-2.0
"""Personal data: export and erasure of one person's data (PLAN P11.14).

Models holding personal data set ``_personal_data = True`` and implement
:meth:`_erase_personal_data` (what erasing a record writes). Then:

* :func:`personal_data` gathers a record's stored values, the records of its One2many fields,
  and every record that points at it (Many2one, Many2many, ``res_model``/``res_id``), with one
  query per referencing table;
* :func:`erase_personal_data` anonymises records: the model's own hook clears their values,
  every model's :meth:`_erase_references` hook removes copies of the erased texts (names,
  addresses, numbers) it keeps elsewhere, attachments of the records are deleted, and the audit
  log records the erasure without the erased values. References stay: an order keeps pointing
  at its (now anonymous) customer.
"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa

from modora import _
from modora.addons.base.models.sys_audit import audit
from modora.addons.base.models.sys_merge import KEEP_REFERENCES
from modora.exceptions import UserError
from modora.orm import fields as f

#: Shortest erased text that other models scrub: shorter values match too much unrelated text.
MIN_TEXT = 4
#: References listed per referencing field in an export.
EXPORT_LIMIT = 1000
ERASED = "[erased]"
_SKIP = frozenset({"create_uid", "write_uid"})


def _value(field: f.Field[Any], value: Any) -> Any:
    """A JSON-friendly export value: display names for relations, ISO dates."""
    if field.type == "many2one":
        return value.display_name if value else None
    if field.type == "many2many":
        return value.mapped("display_name")
    if field.type in ("date", "datetime"):
        return value.isoformat() if value else None
    return value if value is not False else None


def _values(record: Any) -> dict[str, Any]:
    names = [
        name for name, field in record._fields.items()
        if field.saved and not field.private and field.type not in ("binary", "one2many")
        and name not in _SKIP
    ]  # fmt: skip
    return {name: _value(record._fields[name], record[name]) for name in names}


def personal_data(record: Any) -> dict[str, Any]:
    """Everything stored about ``record`` and everything referring to it, as JSON data."""
    record.ensure_one()
    if not getattr(record, "_personal_data", False):
        raise UserError(
            _("{record} records hold no personal data to export.", record=record._description)
        )
    record.check_access("read")
    root = record.env(su=True)
    data: dict[str, Any] = {
        "model": record._name,
        "id": record.id,
        "name": record.display_name,
        "values": _values(record),
    }
    children: dict[str, list[dict[str, Any]]] = {}
    for name, field in record._fields.items():
        if field.type == "one2many" and field.store and not field.private:
            rows = record.with_env(root)[name]
            if rows and rows._name != record._name:
                children[name] = [{"id": row.id, **_values(row)} for row in rows]
    data["records"] = children
    references: list[dict[str, Any]] = []
    registry = record.env.registry
    for field in registry.fields_referencing.get(record._name, ()):
        if field.type not in ("many2one", "many2many") or field.model_name == record._name:
            continue
        other = root[field.model_name]
        if other._transient or other._abstract:
            continue
        found = other.search([(field.name, "in", [record.id])], limit=EXPORT_LIMIT)
        if found:
            references.append({
                "model": field.model_name, "description": other._description,
                "field": field.name, "records": [[r.id, r.display_name] for r in found],
            })  # fmt: skip
    for name, cls in registry.models.items():
        if name in KEEP_REFERENCES or cls._abstract or cls._transient:
            continue
        if not ("res_model" in cls._fields and "res_id" in cls._fields):
            continue
        found = root[name].search(
            [("res_model", "=", record._name), ("res_id", "=", record.id)], limit=EXPORT_LIMIT
        )
        if found:
            references.append({
                "model": name, "description": cls._description, "field": "res_id",
                "records": [[r.id, r.display_name] for r in found],
            })  # fmt: skip
    for name, cls in registry.models.items():
        if not cls._abstract:
            references += root[name]._export_references(record._name, [record.id])
    data["references"] = references
    audit(record.env, {"event": "export", "model": record._name, "res_id": record.id,
                       "description": f"Exported the personal data of {record._name} #{record.id}"})  # fmt: skip
    return data


def erase_personal_data(records: Any) -> Any:
    """Anonymise ``records`` (see the module docstring); returns them."""
    if not records:
        return records
    if not getattr(records, "_personal_data", False):
        raise UserError(
            _("{records} records hold no personal data to erase.", records=records._description)
        )
    records.check_access("unlink")
    env = records.env
    texts = sorted(
        {t for t in records._personal_texts() if isinstance(t, str) and len(t) >= MIN_TEXT},
        key=len, reverse=True,
    )  # fmt: skip
    model_name = records._name
    ids = sorted(records.ids)
    records._erase_personal_data()
    env.flush_all()
    root = env(su=True)
    for name, cls in env.registry.models.items():
        if not cls._abstract:
            root[name]._erase_references(model_name, ids, texts)
    attachments = root["sys.attachment"].search(
        [("res_model", "=", model_name), ("res_id", "in", ids)]
    )
    attachments.unlink()
    env.invalidate_all(flush=False)
    for id_ in ids:
        audit(env, {"event": "erase", "model": model_name, "res_id": id_,
                    "description": f"Erased the personal data of {model_name} #{id_}"})  # fmt: skip
    return records


def scrub(cr: Any, table: sa.Table, columns: list[str], texts: list[str], where: Any) -> None:
    """Replace every text of ``texts`` by ``[erased]`` in ``columns`` of the rows matching
    ``where`` that contain one of them (one statement)."""
    if not texts or not columns:
        return
    values = {}
    for name in columns:
        expr: Any = table.c[name]
        for text in texts:
            expr = sa.func.replace(expr, text, ERASED)
        values[name] = expr
    contains = sa.or_(*[table.c[name].contains(text, autoescape=True)
                        for name in columns for text in texts])  # fmt: skip
    cr.execute(sa.update(table).where(where, contains).values(values))
