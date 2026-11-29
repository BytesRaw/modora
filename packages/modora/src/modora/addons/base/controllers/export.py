# SPDX-License-Identifier: Apache-2.0
"""``POST /web/export/<csv|xlsx>``: download records as a file (PLAN P7.7)."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from starlette.responses import Response

from modora.http import BadRequest, Controller, request, route
from modora.tools.tabular import write_csv, write_xlsx

MAX_EXPORT = 100_000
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
        ``fields``, as a CSV or XLSX file (``headers``: column titles)."""
        if format not in TYPES:
            raise BadRequest("format must be csv or xlsx")
        if not fields or not all(isinstance(f, str) for f in fields):
            raise BadRequest("fields must be a list of field paths")
        env = request.env
        if model not in env:
            raise BadRequest(f"unknown model {model!r}")
        records = env[model]
        records = records.browse(ids) if ids else records.search(domain or [], limit=MAX_EXPORT)
        rows = records.exists().export_data(fields)
        titles = headers if headers and len(headers) == len(fields) else fields
        content = write_csv(titles, rows) if format == "csv" else write_xlsx(titles, rows)
        name = f"{records._description or model}.{format}"
        return Response(
            content,
            media_type=TYPES[format],
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name, safe='')}"},
        )
