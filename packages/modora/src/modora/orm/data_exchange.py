# SPDX-License-Identifier: Apache-2.0
"""Exporting records to rows and loading rows into records (PLAN P7.7).

Columns are field paths:

* ``name``, ``customer_id/country_id/code``: values; a relational field shows its records'
  display names (several, separated by ``, ``); selections show their labels;
* ``id``: the record's external id; ``.id``: its database id;
* ``customer_id/id``, ``customer_id/.id``: a relation by external id or database id.

:func:`load_rows` is batch first: relations are resolved with one query per column (by name,
external id or id), new records are created with one ``create`` call, rows naming an existing
record (``id`` or ``.id``) update it. It is all or nothing: when a row has an error nothing is
written and every error is reported with its row number.

Datetimes are in UTC, as everywhere in the API; with a time zone (``zone``, the option ``tz``)
those of the rows are the times of its clocks, which is what files for people hold.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date, datetime
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from modora.exceptions import UserError
from modora.tools import timezones
from modora.tools.i18n import _

if TYPE_CHECKING:
    from modora.orm.models import BaseModel

__all__ = ["export_rows", "importable_fields", "load_rows"]

_TRUE = {"1", "true", "yes", "y", "x", "on", "vrai", "oui"}
_FALSE = {"0", "false", "no", "n", "off", "", "faux", "non"}
_IMPORT_MODULE = "__import__"
_NOT_IMPORTABLE = {"id", "display_name", "create_uid", "create_date", "write_uid", "write_date"}


# ---------------------------------------------------------------- export


def _external_ids(records: BaseModel) -> dict[int, str]:
    if "sys.external_id" not in records.env.registry or not records:
        return {}
    rows = records.env(su=True)["sys.external_id"].search_read(
        [("model", "=", records._name), ("res_id", "in", records.ids)], ["module", "name", "res_id"]
    )
    return {row["res_id"]: f"{row['module']}.{row['name']}" for row in rows}


def _cell(field: Any, value: Any, record: BaseModel, zone: ZoneInfo | None) -> Any:
    if field.type in ("many2one", "one2many", "many2many"):
        return ", ".join(value.mapped("display_name")) or None
    if field.type == "selection":
        return dict(field.get_values(record)).get(value, value) if value else None
    if field.type == "binary":
        return None
    if field.type == "boolean":
        return bool(value)
    if value is False:
        return None
    if zone is not None and isinstance(value, datetime):
        return timezones.to_local(value, zone)
    return value


def export_rows(
    records: BaseModel, paths: Sequence[str], zone: ZoneInfo | None = None
) -> list[list[Any]]:
    """One row per record with the values of ``paths`` (see the module docstring)."""
    parsed = [path.split("/") for path in paths]
    for parts in parsed:
        model = records
        for i, part in enumerate(parts):
            if part in ("id", ".id") and i == len(parts) - 1:
                break
            if part not in model._fields:
                raise ValueError(f"{model._name} has no field {part!r}")
            field = model._fields[part]
            if field.private or field.groups:
                model._check_field_access([part], "export")
            if i < len(parts) - 1:
                if not field.relational:
                    raise ValueError(f"{'/'.join(parts)}: {part} is not relational")
                model = model.env[field.comodel_name]
    xids: dict[str, dict[int, str]] = {}
    if ["id"] in parsed:  # the records' own external ids, in one query
        xids[records._name] = _external_ids(records)
    rows: list[list[Any]] = []
    for record in records:
        row: list[Any] = []
        for parts in parsed:
            target: Any = record
            value: Any = None
            for i, part in enumerate(parts):
                last = i == len(parts) - 1
                if last and part == ".id":
                    value = ", ".join(str(i) for i in target.ids) or None
                    if len(target) == 1:
                        value = target.id
                elif last and part == "id":
                    known = xids.setdefault(target._name, {})
                    missing = target.browse([i for i in target.ids if i not in known])
                    if missing:
                        known.update(_external_ids(missing))
                    value = ", ".join(known[i] for i in target.ids if i in known) or None
                elif last:
                    field = target._fields[part]
                    value = _cell(field, target[part], target, zone) if len(target) == 1 else None
                else:
                    target = target[part] if len(target) == 1 else target.browse()
            row.append(value)
        rows.append(row)
    return rows


# ---------------------------------------------------------------- import


def importable_fields(model: BaseModel) -> list[dict[str, Any]]:
    """The columns an import may fill: stored, writable fields (and ``id``)."""
    result = [{"name": "id", "string": "External ID", "type": "char", "required": False}]
    readable = set(model._readable_fields())
    for name, field in model._fields.items():
        if (
            name in _NOT_IMPORTABLE
            or name not in readable
            or not (field.store or field.custom)
            or field.readonly
            or field.type in ("binary", "one2many", "json")
        ):
            continue
        result.append({"name": name, "string": field.string, "type": field.type,
                       "required": bool(field.required), "relation": field.comodel_name})  # fmt: skip
    return result


class _RowError(Exception):
    pass


def _number(value: Any, decimal: str, thousands: str, integer: bool) -> Any:
    if value is None or value == "":
        return 0 if integer else 0.0
    if isinstance(value, bool):
        raise _RowError(f"not a number: {value!r}")
    if isinstance(value, int | float):
        number = value
    else:
        text = str(value).strip().replace("\N{NO-BREAK SPACE}", "").replace(" ", "")
        if thousands:
            text = text.replace(thousands, "")
        if decimal != ".":
            text = text.replace(decimal, ".")
        try:
            number = float(text)
        except ValueError:
            raise _RowError(f"not a number: {value!r}") from None
    if integer:
        if float(number) != int(number):
            raise _RowError(f"not a whole number: {value!r}")
        return int(number)
    return float(number)


def _date(value: Any, kind: str, date_format: str | None, zone: ZoneInfo) -> Any:
    if value is None or value == "":
        return False
    moment = _moment(value, kind, date_format)
    if kind == "date":
        return moment.date()
    return moment if moment.tzinfo is not None else timezones.to_utc(moment, zone)


def _moment(value: Any, kind: str, date_format: str | None) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    text = str(value).strip()
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        moment = None
        if date_format:
            try:
                moment = datetime.strptime(text, date_format)
            except ValueError:
                moment = None
    if moment is None:
        raise _RowError(f"not a {kind}: {value!r}")
    return moment


def _xml_key(text: str) -> tuple[str, str]:
    module, _, name = text.strip().partition(".")
    return (module, name) if name else (_IMPORT_MODULE, module)


class _Relations:
    """Resolves the cells of one relational column, in one query."""

    def __init__(self, model: BaseModel, field: Any, mode: str) -> None:
        self.comodel = model.env[field.comodel_name]
        self.mode = mode  # "name", "id", ".id"
        self.many = field.type == "many2many"
        self.found: dict[str, int] = {}
        self.ambiguous: set[str] = set()

    def keys(self, cell: Any) -> list[str]:
        if cell is None or cell == "":
            return []
        text = str(int(cell)) if isinstance(cell, float) and cell.is_integer() else str(cell)
        parts = re.split(r"\s*,\s*", text.strip()) if self.many else [text.strip()]
        return [part for part in parts if part]

    def resolve(self, keys: set[str]) -> None:
        if not keys:
            return
        comodel = self.comodel
        if self.mode == ".id":
            ids = {int(k) for k in keys if k.isdigit()}
            existing = set(comodel.browse(sorted(ids)).exists().ids)
            self.found = {k: int(k) for k in keys if k.isdigit() and int(k) in existing}
        elif self.mode == "id":
            pairs = {k: _xml_key(k) for k in keys}
            rows = comodel.env(su=True)["sys.external_id"].search_read(
                [("model", "=", comodel._name),
                 ("name", "in", sorted({name for _m, name in pairs.values()}))],
                ["module", "name", "res_id"],
            )  # fmt: skip
            by_pair = {(r["module"], r["name"]): r["res_id"] for r in rows}
            self.found = {k: by_pair[p] for k, p in pairs.items() if p in by_pair}
        else:
            rec_name = comodel._rec_name or ("name" if "name" in comodel._fields else None)
            if rec_name is None or rec_name not in comodel._fields:
                raise UserError(
                    _("{comodel} records cannot be found by name; use /id.", comodel=comodel._name)
                )
            matches = comodel.search_read([(rec_name, "in", sorted(keys))], [rec_name])
            for match in matches:
                key = match[rec_name]
                if key in self.found:
                    self.ambiguous.add(key)
                self.found.setdefault(key, match["id"])

    def convert(self, cell: Any) -> Any:
        keys = self.keys(cell)
        ids = []
        for key in keys:
            if key in self.ambiguous:
                raise _RowError(f"several {self.comodel._description or self.comodel._name} "
                                f"records are named {key!r}")  # fmt: skip
            if key not in self.found:
                raise _RowError(f"no {self.comodel._description or self.comodel._name} {key!r}")
            ids.append(self.found[key])
        if self.many:
            return [("set", 0, ids)]
        return ids[0] if ids else False


def load_rows(
    model: BaseModel,
    fields: Sequence[str | None],
    rows: Sequence[Sequence[Any]],
    *,
    options: dict[str, Any] | None = None,
    first_row: int = 2,
) -> dict[str, Any]:
    """Create or update records from ``rows`` (columns named by ``fields``; ``None`` skips a
    column). Returns ``{"ids", "created", "updated", "messages"}``; messages carry the row
    number (``first_row`` is the number of ``rows[0]``, 2 after a header line)."""
    options = options or {}
    decimal = options.get("decimal_separator", ".")
    thousands = options.get("thousands_separator", "," if decimal == "." else ".")
    date_format = options.get("date_format")
    zone = timezones.zone(options.get("tz"))
    columns: list[tuple[int, str, Any, str]] = []  # index, field name, field, mode
    record_key: tuple[int, str] | None = None
    seen: set[str] = set()
    for index, spec in enumerate(fields):
        if not spec:
            continue
        if spec in ("id", ".id"):
            record_key = (index, spec)
            continue
        name, _slash, mode = spec.partition("/")
        field = model._fields.get(name)
        if field is None:
            raise UserError(_("{model} has no field {value!r}.", model=model._name, value=name))
        if name in seen:
            raise UserError(_("The field {field} is mapped twice.", field=field.string))
        seen.add(name)
        if mode and (not field.relational or mode not in ("id", ".id")):
            raise UserError(_("{spec}: only relations can be given as /id or /.id.", spec=spec))
        if field.type in ("one2many", "binary", "json") or not (field.store or field.custom):
            raise UserError(_("The field {field} cannot be imported.", field=field.string))
        columns.append((index, name, field, mode or ("name" if field.relational else "")))

    relations = {name: _Relations(model, field, mode)
                 for _i, name, field, mode in columns if field.relational}  # fmt: skip
    for index, name, _field, _mode in columns:
        if name in relations:
            keys = {k for row in rows if index < len(row) for k in relations[name].keys(row[index])}
            relations[name].resolve(keys)

    messages: list[dict[str, Any]] = []
    to_create: list[dict[str, Any]] = []
    create_xids: list[str | None] = []
    to_update: list[tuple[int, dict[str, Any]]] = []
    existing: dict[str, int] = {}
    if record_key is not None:
        keys = {str(row[record_key[0]]).strip() for row in rows
                if record_key[0] < len(row) and row[record_key[0]] not in (None, "")}  # fmt: skip
        if record_key[1] == ".id":
            ids = {int(float(k)) for k in keys if k.replace(".0", "").isdigit()}
            existing = {str(i): i for i in model.browse(sorted(ids)).exists().ids}
        else:
            resolver = _Relations.__new__(_Relations)
            resolver.comodel, resolver.mode, resolver.many = model, "id", False
            resolver.found, resolver.ambiguous = {}, set()
            resolver.resolve(keys)
            existing = resolver.found

    for offset, row in enumerate(rows):
        number = first_row + offset
        values: dict[str, Any] = {}
        for index, name, field, _mode in columns:
            cell = row[index] if index < len(row) else None
            try:
                values[name] = _convert(model, field, cell, relations.get(name),
                                        decimal, thousands, date_format, zone)  # fmt: skip
            except _RowError as exc:
                messages.append({"row": number, "field": name, "type": "error",
                                 "message": _("{field}: {exc}", field=field.string, exc=exc)})  # fmt: skip
        key = None
        if record_key is not None and record_key[0] < len(row):
            raw = row[record_key[0]]
            key = None if raw in (None, "") else str(raw).strip()
        if key is not None and record_key is not None and record_key[1] == ".id":
            key = key.removesuffix(".0")
            if key not in existing:
                messages.append({"row": number, "field": ".id", "type": "error",
                                 "message": _("no record with id {key}", key=key)})  # fmt: skip
                continue
        if key is not None and key in existing:
            to_update.append((existing[key], values))
        else:
            to_create.append(values)
            create_xids.append(key)
    if any(m["type"] == "error" for m in messages):
        return {"ids": [], "created": 0, "updated": 0, "messages": messages}

    try:
        created = model.create(to_create) if to_create else model.browse()
    except UserError as exc:
        return {"ids": [], "created": 0, "updated": 0,
                "messages": [{"row": None, "field": None, "type": "error", "message": str(exc)}]}  # fmt: skip
    new_xids = [
        {"module": _xml_key(xid)[0], "name": _xml_key(xid)[1], "model": model._name, "res_id": rid}
        for xid, rid in zip(create_xids, created.ids, strict=True)
        if xid
    ]
    if new_xids:
        model.env(su=True)["sys.external_id"].create(new_xids)
    for record_id, values in to_update:
        model.browse(record_id).write(values)
    model.env.flush_all()
    ids = [*created.ids, *(record_id for record_id, _v in to_update)]
    return {"ids": ids, "created": len(created), "updated": len(to_update), "messages": messages}


def _convert(
    model: BaseModel,
    field: Any,
    cell: Any,
    relation: _Relations | None,
    decimal: str,
    thousands: str,
    date_format: str | None,
    zone: ZoneInfo,
) -> Any:
    kind = field.type
    if relation is not None:
        return relation.convert(cell)
    if isinstance(cell, str):
        cell = cell.strip()
    if kind == "boolean":
        if isinstance(cell, bool):
            return cell
        if isinstance(cell, int | float):
            return bool(cell)
        text = str(cell or "").lower()
        if text in _TRUE:
            return True
        if text in _FALSE:
            return False
        raise _RowError(f"not a yes/no value: {cell!r}")
    if kind in ("integer", "float", "monetary"):
        return _number(cell, decimal, thousands, kind == "integer")
    if kind in ("date", "datetime"):
        return _date(cell, kind, date_format, zone)
    if cell is None or cell == "":
        return False
    if kind == "selection":
        choices = field.get_values(model)
        text = str(cell)
        for key, _label in choices:
            if text == key:
                return key
        for key, label in choices:
            if text.lower() == str(label).lower():
                return key
        raise _RowError(f"{cell!r} is not one of {', '.join(str(label) for _k, label in choices)}")
    if isinstance(cell, float) and cell.is_integer():
        return str(int(cell))
    if isinstance(cell, datetime | date):
        return cell.isoformat()
    return str(cell)
