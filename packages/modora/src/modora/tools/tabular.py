# SPDX-License-Identifier: Apache-2.0
"""Reading and writing tables: CSV, and spreadsheets (XLSX, XLS, ODS) with python-calamine
(read) and xlsxwriter (write). Used by import/export (PLAN P7.7)."""

from __future__ import annotations

import csv
import io
from collections.abc import Sequence
from datetime import date, datetime
from typing import Any

__all__ = ["SPREADSHEET_TYPES", "TabularError", "file_type", "read_table", "write_csv",
           "write_pivot_xlsx", "write_xlsx"]  # fmt: skip

SPREADSHEET_TYPES = ("xlsx", "xls", "xlsm", "xlsb", "ods")
MAX_ROWS = 1_000_000


class TabularError(ValueError):
    """The file cannot be read as a table."""


def file_type(filename: str | None, content: bytes) -> str:
    """``csv`` or a spreadsheet type, from the file name, else from the content."""
    suffix = (filename or "").rsplit(".", 1)[-1].lower() if filename and "." in filename else ""
    if suffix in ("csv", "txt", "tsv", *SPREADSHEET_TYPES):
        return "csv" if suffix in ("txt", "tsv") else suffix
    if content.startswith(b"PK\x03\x04"):
        return "xlsx"
    if content.startswith(b"\xd0\xcf\x11\xe0"):
        return "xls"
    return "csv"


def _decode(content: bytes, encoding: str | None) -> str:
    if encoding:
        return content.decode(encoding)
    for candidate in ("utf-8-sig", "cp1252"):
        try:
            return content.decode(candidate)
        except UnicodeDecodeError:
            continue
    return content.decode("latin-1")


def read_table(
    content: bytes,
    *,
    filename: str | None = None,
    separator: str | None = None,
    encoding: str | None = None,
    sheet: str | int | None = None,
) -> list[list[Any]]:
    """The rows of a CSV file or spreadsheet sheet (cells as text, numbers, booleans, dates)."""
    kind = file_type(filename, content)
    if kind == "csv":
        text = _decode(content, encoding)
        if separator is None:
            try:
                separator = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|").delimiter
            except csv.Error:
                separator = ","
        rows = list(csv.reader(io.StringIO(text), delimiter=separator))
    else:
        import python_calamine

        try:
            workbook = python_calamine.CalamineWorkbook.from_filelike(io.BytesIO(content))
            if isinstance(sheet, str):
                data = workbook.get_sheet_by_name(sheet)
            else:
                data = workbook.get_sheet_by_index(sheet or 0)
            rows = data.to_python(skip_empty_area=True)
        except Exception as exc:
            raise TabularError(f"cannot read the {kind} file: {exc}") from None
    if len(rows) > MAX_ROWS:
        raise TabularError(f"too many rows (more than {MAX_ROWS})")
    # drop empty trailing rows
    while rows and all(cell in ("", None) for cell in rows[-1]):
        rows.pop()
    return [list(row) for row in rows]


def write_csv(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> bytes:
    """A UTF-8 CSV file (with a byte-order mark, for spreadsheet programs)."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(headers)
    for row in rows:
        writer.writerow(["" if cell is None or cell is False else _text(cell) for cell in row])
    return ("﻿" + buffer.getvalue()).encode("utf-8")


def _text(cell: Any) -> Any:
    if isinstance(cell, datetime):
        return cell.isoformat(sep=" ", timespec="seconds")
    if isinstance(cell, date):
        return cell.isoformat()
    return cell


def write_xlsx(
    headers: Sequence[str], rows: Sequence[Sequence[Any]], sheet: str = "Export"
) -> bytes:
    """An XLSX workbook with one sheet: a bold header row, then the rows (typed cells)."""
    import xlsxwriter

    buffer = io.BytesIO()
    workbook = xlsxwriter.Workbook(buffer, {"in_memory": True, "strings_to_formulas": False,
                                            "strings_to_urls": False})  # fmt: skip
    worksheet = workbook.add_worksheet(sheet[:31])
    bold = workbook.add_format({"bold": True})
    date_format = workbook.add_format({"num_format": "yyyy-mm-dd"})
    datetime_format = workbook.add_format({"num_format": "yyyy-mm-dd hh:mm:ss"})
    worksheet.write_row(0, 0, list(headers), bold)
    widths = [len(str(h)) for h in headers]
    for r, row in enumerate(rows, start=1):
        for c, cell in enumerate(row):
            if cell is None or (cell is False and not isinstance(cell, bool)):
                continue
            if isinstance(cell, datetime):
                worksheet.write_datetime(r, c, cell, datetime_format)
            elif isinstance(cell, date):
                worksheet.write_datetime(
                    r, c, datetime(cell.year, cell.month, cell.day), date_format
                )
            elif isinstance(cell, bool):
                worksheet.write_boolean(r, c, cell)
            elif isinstance(cell, int | float):
                worksheet.write_number(r, c, cell)
            else:
                worksheet.write_string(r, c, str(cell))
            if c < len(widths):
                widths[c] = max(widths[c], min(len(str(cell)), 60))
    for c, width in enumerate(widths):
        worksheet.set_column(c, c, width + 2)
    worksheet.freeze_panes(1, 0)
    workbook.close()
    return buffer.getvalue()


def write_pivot_xlsx(
    header: Sequence[Sequence[tuple[str, int]]],
    rows: Sequence[tuple[str, int, Sequence[float | None]]],
    sheet: str = "Pivot",
) -> bytes:
    """An XLSX workbook of a pivot table: ``header`` rows of ``(text, columns it spans)``
    above the numbers, then ``rows`` of ``(label, level, numbers)``, labels indented by level
    and the rows of the first level in bold."""
    import xlsxwriter

    buffer = io.BytesIO()
    workbook = xlsxwriter.Workbook(buffer, {"in_memory": True, "strings_to_formulas": False,
                                            "strings_to_urls": False})  # fmt: skip
    worksheet = workbook.add_worksheet(sheet[:31])
    title = workbook.add_format({"bold": True, "align": "center", "bottom": 1})
    formats: dict[int, tuple[Any, Any]] = {}
    for r, cells in enumerate(header):
        column = 1
        for text, span in cells:
            if span > 1:
                worksheet.merge_range(r, column, r, column + span - 1, text, title)
            else:
                worksheet.write_string(r, column, text, title)
            column += span
    width = 12
    for r, (label, level, numbers) in enumerate(rows, start=len(header)):
        if level not in formats:
            look = {"bold": level == 0}
            formats[level] = (
                workbook.add_format({**look, "indent": min(level, 15)}),
                workbook.add_format({**look, "num_format": "#,##0.##"}),
            )
        text_format, number_format = formats[level]
        worksheet.write_string(r, 0, label, text_format)
        width = max(width, min(len(label) + 2 * level + 2, 60))
        for c, number in enumerate(numbers, start=1):
            if number is not None:
                worksheet.write_number(r, c, number, number_format)
    worksheet.set_column(0, 0, width)
    worksheet.set_column(1, 1 + max((len(row[2]) for row in rows), default=0), 14)
    worksheet.freeze_panes(len(header), 1)
    workbook.close()
    return buffer.getvalue()
