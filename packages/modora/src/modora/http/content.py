# SPDX-License-Identifier: Apache-2.0
"""Attachment downloads and uploads.

Downloads check access inside the request transaction, then stream the file store file
after the commit (file store files are content-addressed and outlive their attachments for a
grace period, so the path stays valid). Contents kept in the database are sent from memory.
Responses carry the checksum as ``ETag`` (``If-None-Match`` gives ``304``), and types a
browser could run as a page (HTML, SVG, XML) are always sent as downloads.

Uploads are written to the file store in chunks while their SHA-256 is computed, so a large
file never sits in memory; without a file store the content goes to the database column.
"""

from __future__ import annotations

import mimetypes
from typing import Any
from urllib.parse import quote

from starlette.datastructures import UploadFile
from starlette.responses import FileResponse, RedirectResponse, Response

from modora.http.errors import BadRequest, NotFound

__all__ = ["attachment_response", "field_response", "send_attachment", "upload_files"]

_ACTIVE_TYPES = (
    "text/html",
    "application/xhtml+xml",
    "image/svg+xml",
    "text/xml",
    "application/xml",
)
_HEAD_SIZE = 512


def _disposition(mimetype: str, download: bool) -> str:
    risky = mimetype.split(";")[0].strip().lower() in _ACTIVE_TYPES
    return "attachment" if download or risky else "inline"


def _headers(checksum: str | None) -> dict[str, str]:
    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=0"}
    if checksum:
        headers["ETag"] = f'"{checksum}"'
    return headers


def _not_modified(request: Any, checksum: str | None) -> bool:
    sent = request.headers.get("if-none-match")
    return bool(checksum and sent and sent.strip() in (f'"{checksum}"', checksum, "*"))


def _send(
    request: Any,
    *,
    name: str,
    mimetype: str,
    checksum: str | None,
    path: Any = None,
    content: bytes | None = None,
    download: bool = False,
) -> Response:
    headers = _headers(checksum)
    if _not_modified(request, checksum):
        return Response(status_code=304, headers=headers)
    disposition = _disposition(mimetype, download)
    if path is not None:
        return FileResponse(
            path, media_type=mimetype, filename=name, headers=headers,
            content_disposition_type=disposition,
        )  # fmt: skip
    quoted = quote(name)
    if quoted == name:
        headers["Content-Disposition"] = f'{disposition}; filename="{name}"'
    else:
        headers["Content-Disposition"] = f"{disposition}; filename*=utf-8''{quoted}"
    return Response(content or b"", media_type=mimetype, headers=headers)


def _check_linked_record(env: Any, attachment: Any) -> None:
    """Non-public attachments of a record need read access to that record (and its field)."""
    if attachment.public or not attachment.res_model or not attachment.res_id:
        return
    if attachment.res_model not in env.registry:
        return
    record = env[attachment.res_model].browse(attachment.res_id)
    record.check_access("read")
    if attachment.res_field:
        record._check_field_access([attachment.res_field], "read")


def attachment_response(request: Any, attachment_id: int, download: bool = False) -> Response:
    """The content of attachment ``attachment_id`` for the request's user."""

    env = request.env
    attachment = env["sys.attachment"].browse(attachment_id)
    if not attachment.exists():
        raise NotFound(f"Attachment {attachment_id} not found")
    attachment.check_access("read")
    _check_linked_record(env, attachment)
    data = attachment.sudo()
    if data.type == "url":
        url = data.url or ""
        if not url.startswith(("https://", "http://", "/")) or url.startswith("//"):
            raise NotFound(f"Attachment {attachment_id} has no web address")
        return RedirectResponse(url, status_code=303)
    return send_attachment(request, data, data.name or f"attachment-{attachment_id}", download)


def field_response(
    request: Any,
    model: str,
    record_id: int,
    field_name: str,
    filename: str | None = None,
    download: bool = False,
) -> Response:
    """The content of binary field ``field_name`` of a record."""
    from modora.addons.base.models.sys_attachment import _guess_mimetype

    env = request.env
    if model not in env.registry:
        raise NotFound(f"Unknown model {model!r}")
    records = env[model]
    field = records._fields.get(field_name)
    if field is None or field.type != "binary":
        raise NotFound(f"{model} has no binary field {field_name!r}")
    record = records.browse(record_id)
    if not record.exists():
        raise NotFound(f"{model} {record_id} not found")
    record.check_access("read")
    record._check_field_access([field_name], "read")
    name = filename or f"{model.replace('.', '_')}-{record_id}-{field_name}"
    if field.attachment:  # type: ignore[attr-defined]
        found = (
            env["sys.attachment"]
            .sudo()
            .search(
                [
                    ("res_model", "=", model),
                    ("res_id", "=", record_id),
                    ("res_field", "=", field_name),
                ],
                limit=1,
            )
        )
        if not found:
            return Response(status_code=204)
        return send_attachment(request, found, name, download)
    content = record[field_name] or b""
    if not content:
        return Response(status_code=204)
    from modora.tools.filestore import checksum

    return _send(
        request, name=name, mimetype=_guess_mimetype(name, content[:_HEAD_SIZE]),
        checksum=checksum(content), content=content, download=download,
    )  # fmt: skip


def send_attachment(request: Any, attachment: Any, name: str, download: bool) -> Response:
    """Send an attachment the caller checked access for (from the file store or the
    database column)."""
    from modora.addons.base.models.sys_attachment import filestore_of

    mimetype = attachment.mimetype or "application/octet-stream"
    store = filestore_of(request.env)
    if attachment.store_path and store is not None:
        path = store.path(attachment.store_path)
        if not path.is_file():
            raise NotFound(f"The file of attachment {attachment.id} is missing")
        return _send(
            request, name=name, mimetype=mimetype, checksum=attachment.checksum, path=path,
            download=download,
        )  # fmt: skip
    return _send(
        request, name=name, mimetype=mimetype, checksum=attachment.checksum,
        content=attachment.db_content or b"", download=download,
    )  # fmt: skip


def upload_files(
    request: Any, files: list[UploadFile], res_model: str | None, res_id: int | None
) -> list[dict[str, Any]]:
    """Create one attachment per uploaded file (linked to ``res_model``/``res_id``)."""
    from modora.addons.base.models.sys_attachment import _guess_mimetype, filestore_of

    env = request.env
    attachments = env["sys.attachment"]
    attachments.check_access("create")
    if res_model:
        if res_model not in env.registry:
            raise BadRequest(f"Unknown model {res_model!r}")
        if res_id:
            target = env[res_model].browse(res_id)
            if not target.exists():
                raise NotFound(f"{res_model} {res_id} not found")
            target.check_access("write")
    store = filestore_of(env)
    vals_list = []
    for upload in files:
        name = (upload.filename or "upload").replace("\\", "/").rsplit("/", 1)[-1] or "upload"
        upload.file.seek(0)
        head = upload.file.read(_HEAD_SIZE)
        upload.file.seek(0)
        mimetype = mimetypes.guess_type(name)[0] or _guess_mimetype(name, head)
        values: dict[str, Any] = {
            "name": name, "res_model": res_model or None, "res_id": res_id or None,
            "mimetype": mimetype,
        }  # fmt: skip
        if store is not None:
            relative, size, digest = store.write_stream(upload.file)
            values.update(store_path=relative, size=size, checksum=digest)
        else:
            values["content"] = upload.file.read()
        vals_list.append(values)
    # sudo: store_path and checksum are set by the server; create_uid stays the user
    created = attachments.sudo().create(vals_list)
    return created.read(["name", "mimetype", "size", "checksum", "res_model", "res_id"])
