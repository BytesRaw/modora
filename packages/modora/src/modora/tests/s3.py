# SPDX-License-Identifier: Apache-2.0
"""A minimal S3-compatible server that keeps its objects in memory, for tests of file stores in a
bucket::

    with S3Server() as s3:
        storage = Storage(None, "s3://files", **s3.options)

It knows what :mod:`modora.tools.bucket` uses (reading with ranges, writing, deleting and listing
objects, signed requests and signed addresses) and refuses a wrong signature or content that does
not have the hash it was signed with. Any bucket name exists.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
from datetime import UTC, datetime
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Self
from urllib.parse import parse_qsl, unquote, urlsplit
from xml.sax.saxutils import escape

from modora.tools.bucket import Signer

__all__ = ["S3Server"]

ACCESS_KEY, SECRET_KEY = "test-access", "test-secret"


class _Handler(BaseHTTPRequestHandler):
    server: _Server
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def answer(self, status: int, body: bytes = b"", **headers: str) -> None:
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.send_header("Content-Length", headers.get("length") or str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def refuse(self, status: int, code: str) -> None:
        text = f"<Error><Code>{code}</Code><Message>from the test server</Message></Error>"
        self.answer(status, text.encode(), Content_Type="application/xml")

    def _signed(self, path: str, query: dict[str, str]) -> bool:
        signer, host = self.server.signer, self.headers["host"]
        if "X-Amz-Signature" in query:
            sent = query.pop("X-Amz-Signature")
            begin = datetime.strptime(query["X-Amz-Date"], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
            seconds = int(query["X-Amz-Expires"])
            if (datetime.now(UTC) - begin).total_seconds() > seconds:
                return False
            rest = {k: v for k, v in query.items() if not k.startswith("X-Amz-")}
            return signer.address(self.command, host, path, rest, seconds, begin).endswith(sent)
        sent = self.headers.get("authorization", "")
        names = re.search(r"SignedHeaders=([^,]+)", sent)
        if not names:
            return False
        extra = {
            name: self.headers[name]
            for name in names[1].split(";")
            if name not in ("host", "x-amz-date", "x-amz-content-sha256")
        }
        begin = datetime.strptime(self.headers["x-amz-date"], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        payload = self.headers["x-amz-content-sha256"]
        made = signer.headers(self.command, host, path, query, extra, payload, begin)
        return made["Authorization"] == sent

    def handle_request(self) -> None:
        size = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(size)
        parts = urlsplit(self.path)
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        server = self.server
        with server.lock:
            server.requests.append((self.command, unquote(parts.path)))
            if server.failures > 0:
                server.failures -= 1
                return self.refuse(503, "SlowDown")
        if not self._signed(parts.path, query):
            return self.refuse(403, "SignatureDoesNotMatch")
        key = unquote(parts.path).lstrip("/")
        if "/" not in key and self.command in ("HEAD", "PUT"):  # every bucket exists
            return self.answer(200)
        with server.lock:
            found = server.objects.get(key)
        if self.command == "PUT":
            if hashlib.sha256(body).hexdigest() != self.headers["x-amz-content-sha256"]:
                return self.refuse(400, "XAmzContentSHA256Mismatch")
            part = query.get("partNumber")
            with server.lock:
                if part is not None:
                    server.parts.setdefault(query["uploadId"], {})[int(part)] = body
                else:
                    server.objects[key] = (body, time.time())
            return self.answer(200, ETag=f'"{hashlib.md5(body).hexdigest()}"')
        if self.command == "POST":
            return self._parts(key, query, body)
        if self.command == "DELETE":
            with server.lock:
                if "uploadId" in query:
                    server.parts.pop(query["uploadId"], None)
                    return self.answer(204)
                server.objects.pop(key, None)
            return self.answer(204)
        if "list-type" in query:
            return self._list(key, query)
        if found is None:
            return self.refuse(404, "NoSuchKey")
        content, when = found
        headers = {"Last_Modified": formatdate(when, usegmt=True), "Accept_Ranges": "bytes"}
        for name in ("content-type", "content-disposition", "cache-control"):
            if value := query.get(f"response-{name}"):
                headers[name.replace("-", "_")] = value
        wanted = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("range") or "")
        if not wanted or wanted[0] == "bytes=-":
            return self.answer(200, content, **headers)
        if wanted[1]:
            first, last = int(wanted[1]), int(wanted[2] or len(content))
        else:
            first, last = max(0, len(content) - int(wanted[2])), len(content)
        last = min(last, len(content) - 1)
        if first > last:
            return self.refuse(416, "InvalidRange")
        headers["Content_Range"] = f"bytes {first}-{last}/{len(content)}"
        return self.answer(206, content[first : last + 1], **headers)

    def _parts(self, key: str, query: dict[str, str], body: bytes) -> None:
        """Begin or complete an upload in parts."""
        server = self.server
        if "uploads" in query:
            text = f"<InitiateMultipartUploadResult><UploadId>{key}-1</UploadId></InitiateMultipartUploadResult>"
            return self.answer(200, text.encode(), Content_Type="application/xml")
        named = re.findall(rb"<PartNumber>(\d+)</PartNumber><ETag>([^<]+)</ETag>", body)
        with server.lock:
            parts = server.parts.pop(query["uploadId"], {})
            tags = [f'"{hashlib.md5(parts[n]).hexdigest()}"' for n in sorted(parts)]
            if [int(n) for n, _ in named] != sorted(parts) or [
                t.decode() for _, t in named
            ] != tags:
                return self.refuse(400, "InvalidPart")
            server.objects[key] = (b"".join(parts[n] for n in sorted(parts)), time.time())
        self.answer(200, b"<CompleteMultipartUploadResult/>", Content_Type="application/xml")

    def _list(self, bucket: str, query: dict[str, str]) -> None:
        start = f"{bucket}/{query.get('prefix', '')}"
        after = query.get("continuation-token", "")
        with self.server.lock:
            names = sorted(k for k in self.server.objects if k.startswith(start) and k > after)
            page = [(name, self.server.objects[name]) for name in names[: self.server.page]]
        more = len(names) > len(page)
        rows = "".join(
            f"<Contents><Key>{escape(name.removeprefix(bucket + '/'))}</Key><LastModified>"
            f"{datetime.fromtimestamp(when, UTC):%Y-%m-%dT%H:%M:%S.000Z}</LastModified>"
            f"<Size>{len(content)}</Size></Contents>"
            for name, (content, when) in page
        )
        last = escape(page[-1][0]) if page else ""
        token = f"<NextContinuationToken>{last}</NextContinuationToken>"
        text = (
            '<?xml version="1.0"?><ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
            f"<IsTruncated>{'true' if more else 'false'}</IsTruncated>{rows}"
            f"{token if more else ''}</ListBucketResult>"
        )
        self.answer(200, text.encode(), Content_Type="application/xml")

    do_GET = do_HEAD = do_PUT = do_POST = do_DELETE = handle_request


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, page: int) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.page = page
        self.lock = threading.Lock()
        self.signer = Signer(ACCESS_KEY, SECRET_KEY)
        self.objects: dict[str, tuple[bytes, float]] = {}
        self.parts: dict[str, dict[int, bytes]] = {}
        self.requests: list[tuple[str, str]] = []
        self.failures = 0


class S3Server:
    """The server, in a thread of its own; lists come in pages of ``page`` objects."""

    def __init__(self, page: int = 3) -> None:
        self._server = _Server(page)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def options(self) -> dict[str, Any]:
        """The options of :class:`modora.tools.filestore.Storage` for this server."""
        endpoint = f"http://127.0.0.1:{self._server.server_address[1]}"
        return {"endpoint": endpoint, "access_key": ACCESS_KEY, "secret_key": SECRET_KEY}

    @property
    def objects(self) -> dict[str, tuple[bytes, float]]:
        """``<bucket>/<key>`` → its content and when it was written (seconds since 1970)."""
        return self._server.objects

    @property
    def requests(self) -> list[tuple[str, str]]:
        """The method and path of every request, in order."""
        return self._server.requests

    def fail(self, times: int) -> None:
        """Answer the next ``times`` requests with 503."""
        self._server.failures = times

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)
