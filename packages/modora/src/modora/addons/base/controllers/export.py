# SPDX-License-Identifier: Apache-2.0
"""``POST /web/export/<csv|xlsx>``: download records as a file (PLAN P7.7), and
``POST /web/export/pivot``: a pivot table as the client shows it, as a spreadsheet (P13.1)."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from starlette.responses import Response

from modora import _
from modora.http import BadRequest, Controller, request, route
from modora.tools.tabular import write_csv, write_pivot_xlsx, write_xlsx

MAX_EXPORT = 100_000
#: Cells of a pivot table a spreadsheet may hold.
MAX_PIVOT = 1_000_000
MAX_COLUMNS = 16_000
TYPES = {
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


class Export(Controller):
    @route("/web/export/{format}", type="json", auth="user", methods=["POST"])
    def export(
        self,
        format: str,
        model: str,
        fields: list[str],
        headers: list[str] | None = None,
        ids: list[int] | None = None,
        domain: list[Any] | None = None,
    ) -> Response:
        """The records ``ids`` (or matching ``domain``) of ``model`` with the field paths
        ``fields``, as a CSV or XLSX file (``headers``: column titles). Times are those of the
        user's time zone."""
        if format not in TYPES:
            raise BadRequest(_("format must be csv or xlsx"))
        if not fields or not all(isinstance(f, str) for f in fields):
            raise BadRequest(_("fields must be a list of field paths"))
        env = request.env
        if model not in env:
            raise BadRequest(_("unknown model {model!r}", model=model))
        records = env[model]
        records = records.browse(ids) if ids else records.search(domain or [], limit=MAX_EXPORT)
        rows = records.exists().export_data(fields, local=True)
        titles = headers if headers and len(headers) == len(fields) else fields
        content = write_csv(titles, rows) if format == "csv" else write_xlsx(titles, rows)
        return _file(content, f"{records._description or model}.{format}", TYPES[format])

    @route("/web/export/pivot", type="json", auth="user", methods=["POST"])
    def export_pivot(self, model: str, title: str, header: list[Any], rows: list[Any]) -> Response:
        """The pivot table the client shows, as an XLSX file: ``header`` rows of ``[text,
        span]`` above the numbers, ``rows`` of ``[label, level, numbers]``. The numbers come
        from the client, which read them with the user's rights."""
        env = request.env
        if model not in env:
            raise BadRequest(_("unknown model {model!r}", model=model))
        env[model].check_access("read")
        try:
            headings = [[(str(text), int(span)) for text, span in cells] for cells in header]
            lines = [
                (str(label), int(level), [None if n is None else float(n) for n in numbers])
                for label, level, numbers in rows
            ]
        except (TypeError, ValueError):
            raise BadRequest(_("header and rows are not those of a pivot table")) from None
        columns = max((len(numbers) for _, _, numbers in lines), default=0)
        spans = [span for cells in headings for _, span in cells]
        if (
            columns * len(lines) > MAX_PIVOT
            or any(sum(span for _, span in cells) > MAX_COLUMNS for cells in headings)
            or columns > MAX_COLUMNS
            or any(span < 1 for span in spans)
            or any(level < 0 for _, level, _ in lines)
        ):
            raise BadRequest(_("the pivot table does not fit a spreadsheet"))
        if "sys.audit" in env.registry:
            env["sys.audit"]._log(
                "export", f"Exported a pivot table of {env[model]._description or model}",
                model=model, values={"count": len(lines), "fields": []},
            )  # fmt: skip
        return _file(write_pivot_xlsx(headings, lines), f"{title}.xlsx", TYPES["xlsx"])


def _file(content: bytes, name: str, media_type: str) -> Response:
    return Response(
        content,
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name, safe='')}"},
    )
