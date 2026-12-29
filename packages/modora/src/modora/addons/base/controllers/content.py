# SPDX-License-Identifier: Apache-2.0
"""File content: attachment downloads, binary field downloads and uploads
(see :mod:`modora.http.content`)."""

from __future__ import annotations

from typing import Any

from starlette.datastructures import UploadFile
from starlette.responses import Response

from modora import _
from modora.http import BadRequest, Controller, request, route
from modora.http.content import attachment_response, field_response, upload_files


def _flag(value: str | None) -> bool:
    return (value or "").lower() in ("1", "true", "yes")


class Content(Controller):
    @route("/web/content/{attachment_id:int}", type="http", auth="user", methods=["GET"])
    def attachment(self, attachment_id: int, download: str | None = None) -> Response:
        """An attachment's content (``?download=1`` to save it as a file)."""
        return attachment_response(request, attachment_id, _flag(download))

    @route(
        "/web/content/{model}/{record_id:int}/{field}", type="http", auth="user", methods=["GET"]
    )
    def field(
        self,
        model: str,
        record_id: int,
        field: str,
        filename: str | None = None,
        download: str | None = None,
    ) -> Response:
        """The content of a record's binary field."""
        return field_response(request, model, record_id, field, filename, _flag(download))

    @route("/web/upload", type="http", auth="user", methods=["POST"])
    def upload(self) -> list[dict[str, Any]]:
        """Multipart upload: ``file`` fields (one or more), optional ``res_model`` and
        ``res_id`` to attach them to a record. Returns the attachments created."""
        form = request.form
        if form is None:
            raise BadRequest(_("send the files as multipart/form-data"))
        files = [v for v in form.getlist("file") if isinstance(v, UploadFile)]
        if not files:
            raise BadRequest(_("no file uploaded (use the 'file' field)"))
        res_model = form.get("res_model")
        raw_id = form.get("res_id")
        try:
            res_id = int(raw_id) if isinstance(raw_id, str) and raw_id else None
        except ValueError:
            raise BadRequest(_("res_id must be an integer")) from None
        return upload_files(
            request, files, res_model if isinstance(res_model, str) else None, res_id
        )
