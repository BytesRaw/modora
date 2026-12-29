# SPDX-License-Identifier: Apache-2.0
"""Attachment downloads and uploads.

Downloads check access inside the request transaction, then stream the file store file
after the commit (file store files are content-addressed and outlive their attachments for a
grace period, so the path stays valid). Contents kept in the database are sent from memory.
Responses carry the checksum as ``ETag`` (``If-None-Match`` gives ``304``). Only pictures, sound,
films, PDFs and plain texts open in the browser; every other type is sent as a download, since
some (HTML, SVG, XML) could run scripts as a page of Modora.

Files in a bucket (:mod:`modora.tools.bucket`) are passed on as they arrive, or with the option
``file_downloads = signed`` the browser is sent to an address of the bucket that works for a
minute; either way after the same checks.

Uploads are written to the file store in chunks, so a large file never sits in memory; without a
file store the content goes to the database column.
"""

from __future__ import annotations

import logging
import mimetypes
import re
from contextlib import nullcontext
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from starlette.concurrency import iterate_in_threadpool, run_in_threadpool
from starlette.datastructures import Headers, UploadFile
from starlette.responses import (
    FileResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from starlette.types import Receive, Scope, Send

from modora.http.errors import BadRequest, NotFound
from modora.tools.filestore import CHUNK, FileStore, StoreError
from modora.tools.i18n import _

if TYPE_CHECKING:
    from modora.tools.bucket import BucketStore

__all__ = ["attachment_response", "field_response", "send_attachment", "upload_files"]

_SHOWN_TYPES = re.compile(
    r"image/(?!svg)[a-z0-9.-]+|audio/[a-z0-9.-]+|video/[a-z0-9.-]+"
    r"|text/(plain|csv|tab-separated-values|markdown)|application/(pdf|json)"
)
"""What opens in the browser. The type of a file is what its uploader says, so every other one is
sent as a download: browsers run the scripts of pages and of many kinds of XML."""
_TYPE = re.compile(r"[\w.+-]+/[\w.+-]+(\s*;\s*[\w.+-]+=(\"[\w .+-]*\"|[\w.+-]+))*", re.ASCII)
_HEAD_SIZE = 512
SIGNED_SECONDS = 60
"""How long the address of a file in a bucket works (``file_downloads = signed``)."""
_logger = logging.getLogger(__name__)


def _clean_type(mimetype: str | None) -> str:
    """``mimetype`` when it is one type; else (also with a second one behind a comma, which
    browsers read) that of a file nothing is known about."""
    given = (mimetype or "").strip()
    return given if _TYPE.fullmatch(given) else "application/octet-stream"


def _disposition(mimetype: str, download: bool) -> str:
    shown = _SHOWN_TYPES.fullmatch(mimetype.split(";")[0].strip().lower())
    return "inline" if shown and not download else "attachment"


def _disposition_header(mimetype: str, name: str, download: bool) -> str:
    disposition, quoted = _disposition(mimetype, download), quote(name)
    if quoted == name:
        return f'{disposition}; filename="{name}"'
    return f"{disposition}; filename*=utf-8''{quoted}"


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
    if path is not None:
        return FileResponse(
            path, media_type=mimetype, filename=name, headers=headers,
            content_disposition_type=_disposition(mimetype, download),
        )  # fmt: skip
    headers["Content-Disposition"] = _disposition_header(mimetype, name, download)
    return Response(content or b"", media_type=mimetype, headers=headers)


class _BucketResponse(Response):
    """A file of a bucket, passed on in chunks after the transaction; parts of it (``Range``) as
    the bucket gives them."""

    def __init__(self, store: BucketStore, path: str, mimetype: str, headers: dict[str, str]):
        super().__init__(None, media_type=mimetype, headers=headers)
        del self.headers["content-length"]
        self.headers["accept-ranges"] = "bytes"
        self._store = store
        self._path = path

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        asked = Headers(scope=scope)
        part = asked.get("range")
        if part and asked.get("if-range") not in (None, self.headers.get("etag")):
            part = None  # the file changed since the first part: all of it
        try:
            found = await run_in_threadpool(self._store.open, self._path, part)
        except StoreError as exc:
            _logger.error("%s: %s", scope.get("path"), exc)
            failed = PlainTextResponse("503 The file cannot be read right now", 503)
            return await failed(scope, receive, send)
        if found is None:
            _logger.error("%s: %s is missing in the bucket", scope.get("path"), self._path)
            return await PlainTextResponse("404 The file is missing", 404)(scope, receive, send)
        try:
            self.status_code = found.status_code
            for name in ("content-length", "content-range"):
                if name in found.headers:
                    self.headers[name] = found.headers[name]
            empty = scope["method"] == "HEAD" or found.status_code == 416
            if found.status_code == 416:  # the answer of the bucket is about its own names
                self.headers["content-length"] = "0"
            await send({"type": "http.response.start", "status": self.status_code,
                        "headers": self.raw_headers})  # fmt: skip
            if not empty:
                async for chunk in iterate_in_threadpool(found.iter_raw(CHUNK)):
                    await send({"type": "http.response.body", "body": chunk, "more_body": True})
            await send({"type": "http.response.body", "body": b""})
        finally:
            await run_in_threadpool(found.close)


def _send_from_bucket(
    request: Any, store: BucketStore, attachment: Any, name: str, mimetype: str, download: bool
) -> Response:
    headers = _headers(attachment.checksum)
    if _not_modified(request, attachment.checksum):
        return Response(status_code=304, headers=headers)
    disposition = _disposition_header(mimetype, name, download)
    if request.env.registry.storage.signed:
        address = store.signed_address(attachment.store_path, SIGNED_SECONDS, {
            "response-content-type": mimetype, "response-content-disposition": disposition,
            "response-cache-control": "private, max-age=0",
        })  # fmt: skip
        return RedirectResponse(address, status_code=302, headers={"Cache-Control": "no-store"})
    headers["Content-Disposition"] = disposition
    return _BucketResponse(store, attachment.store_path, mimetype, headers)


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

    mimetype = _clean_type(attachment.mimetype)
    store = filestore_of(request.env)
    if attachment.store_path and store is not None:
        if not isinstance(store, FileStore):
            return _send_from_bucket(request, store, attachment, name, mimetype, download)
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
            raise BadRequest(_("Unknown model {res_model!r}", res_model=res_model))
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
            with env.cr.outside() if not isinstance(store, FileStore) else nullcontext():
                relative, size, digest = store.write_stream(upload.file)
            values.update(store_path=relative, size=size, checksum=digest)
        else:
            values["content"] = upload.file.read()
        vals_list.append(values)
    # sudo: store_path and checksum are set by the server; create_uid stays the user
    created = attachments.sudo().create(vals_list)
    return created.read(["name", "mimetype", "size", "checksum", "res_model", "res_id"])
