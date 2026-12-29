# SPDX-License-Identifier: Apache-2.0
"""``GET /report/<pdf|html>/<report>/<ids>``: print records with a report (ARCHITECTURE §9.2)."""

from __future__ import annotations

from urllib.parse import quote

from starlette.responses import Response

from modora import _
from modora.http import BadRequest, Controller, request, route

#: Report HTML only needs its inline styles and embedded images.
HTML_POLICY = "default-src 'none'; img-src data:; style-src 'unsafe-inline'; frame-ancestors 'self'"


class Reports(Controller):
    @route("/report/{format}/{report}/{ids}", type="http", auth="user", methods=["GET"])
    def report(self, format: str, report: str, ids: str, download: str | None = None) -> Response:
        """Render ``report`` (an external id) for the comma-separated record ``ids``, as the
        user; ``?download=1`` saves it as a file."""
        try:
            record_ids = [int(part) for part in ids.split(",") if part]
        except ValueError:
            raise BadRequest(_("ids must be comma-separated record ids")) from None
        if not record_ids:
            raise BadRequest(_("nothing to print"))
        action = request.env["sys.action"]._by_report(report)
        content, filename, mimetype = action._render_report(record_ids, format)
        disposition = "attachment" if (download or "").lower() in ("1", "true") else "inline"
        headers = {
            "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(filename, safe='')}",
            "X-Content-Type-Options": "nosniff",
        }
        if format == "html":
            headers["Content-Security-Policy"] = HTML_POLICY
        return Response(content, media_type=mimetype, headers=headers)
