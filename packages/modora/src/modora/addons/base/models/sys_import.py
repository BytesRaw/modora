# SPDX-License-Identifier: Apache-2.0
"""The import wizard: upload a CSV or spreadsheet, preview it with a suggested column mapping,
test it, then import it (PLAN P7.7)."""

from __future__ import annotations

import re
from typing import Any

from modora import _
from modora.exceptions import UserError
from modora.orm import api, fields, models
from modora.tools.tabular import TabularError, read_table

PREVIEW_ROWS = 10


class _Rollback(Exception):
    pass


def _normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


class SysImport(models.TransientModel):
    _name = "sys.import"
    _description = "Import"

    res_model = fields.Char(string="Model", required=True)
    file = fields.Binary(help="The CSV, XLSX, XLS or ODS file.")
    file_name = fields.Char()

    @api.private
    def _rows(self, options: dict[str, Any]) -> list[list[Any]]:
        self.ensure_one()
        if not self.file:
            raise UserError(_("Choose a file to import."))
        try:
            return read_table(
                self.file,
                filename=self.file_name,
                separator=options.get("separator") or None,
                encoding=options.get("encoding") or None,
                sheet=options.get("sheet"),
            )
        except (TabularError, UnicodeDecodeError, ValueError) as exc:
            raise UserError(_("The file cannot be read: {exc}", exc=exc)) from None

    def preview(self, options: dict[str, Any] | None = None) -> dict[str, Any]:
        """The file's header, first rows and size, the importable fields and, for each
        column, the field it probably fills (by name or label) or ``None``."""
        options = dict(options or {})
        rows = self._rows(options)
        has_header = options.get("has_header", True)
        model = self.env[self.res_model]
        importable = model.importable_fields()
        headers = [str(cell) if cell is not None else "" for cell in rows[0]] if rows else []
        body = rows[1:] if has_header else rows
        by_key: dict[str, str] = {}
        for field in importable:
            name = field["name"]
            by_key.setdefault(_normalize(name), name)
            by_key.setdefault(_normalize(field["string"] or ""), name)
            if field.get("relation"):
                for suffix in ("id", ".id"):
                    by_key.setdefault(_normalize(f"{name}/{suffix}"), f"{name}/{suffix}")
        mapping = [by_key.get(_normalize(header)) if has_header else None for header in headers]
        return {
            "headers": headers if has_header else [f"Column {i + 1}" for i in range(len(headers))],
            "rows": [[_json(cell) for cell in row] for row in body[:PREVIEW_ROWS]],
            "count": len(body),
            "fields": importable,
            "mapping": mapping,
        }

    def execute(
        self,
        fields: list[str | None],
        options: dict[str, Any] | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Import the file with ``fields`` naming each column (``None``: skipped). With
        ``dry_run`` everything is checked and rolled back. Times are those of the user's time
        zone, as in exported files."""
        from modora.orm.data_exchange import load_rows

        options = {"tz": self.env.zone.key, **(options or {})}
        rows = self._rows(options)
        has_header = options.get("has_header", True)
        body = rows[1:] if has_header else rows
        model = self.env[self.res_model]
        if not dry_run:
            return load_rows(model, fields, body, options=options, first_row=2 if has_header else 1)
        result: dict[str, Any] = {}
        try:
            with self.env.cr.savepoint():
                result = load_rows(model, fields, body, options=options,
                                   first_row=2 if has_header else 1)  # fmt: skip
                raise _Rollback
        except _Rollback:
            pass
        return {**result, "ids": [], "dry_run": True}


def _json(cell: Any) -> Any:
    if hasattr(cell, "isoformat"):
        return cell.isoformat()
    return cell
