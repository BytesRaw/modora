# SPDX-License-Identifier: Apache-2.0
"""A file store in a bucket of an S3-compatible service (:mod:`modora.tools.filestore`).

The objects have the names the files of a folder have, ``<prefix>/<database>/<ab>/<abcdef…>``
after the SHA-256 of their content, so what one kind of store holds can be copied to the other as
it is. Requests are signed with AWS Signature Version 4 and name the bucket in the path, which
every such service understands. The hash of what is written is signed too: a service that checks
signatures refuses content that arrived damaged.
"""

from __future__ import annotations

import hashlib
import hmac
import random
import tempfile
import time
from collections.abc import Iterable, Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, BinaryIO
from urllib.parse import quote, urlsplit
from xml.etree import ElementTree

import httpx2 as httpx

from modora.tools.filestore import CHUNK, RELATIVE, StoreError, checksum

__all__ = ["Bucket", "BucketStore", "Signer"]

EMPTY = hashlib.sha256(b"").hexdigest()
UNSIGNED = "UNSIGNED-PAYLOAD"
TRIES = 4
FRESH = 600.0
"""Seconds for which an object found again is not written again (its age starts anew, which
:meth:`BucketStore.collect_garbage` goes by)."""


@dataclass(frozen=True)
class Signer:
    """AWS Signature Version 4 for one service and region."""

    access_key: str
    secret_key: str = field(repr=False)
    region: str = "us-east-1"
    service: str = "s3"

    def headers(
        self, method: str, host: str, path: str, query: Mapping[str, str],
        headers: Mapping[str, str], payload_hash: str, now: datetime,
    ) -> dict[str, str]:  # fmt: skip
        """``headers`` with those that sign the request. ``path`` is encoded already."""
        stamp = now.strftime("%Y%m%dT%H%M%SZ")
        signed = {**headers, "x-amz-content-sha256": payload_hash, "x-amz-date": stamp}
        names, signature = self._sign(
            method, path, _query(query), {**signed, "host": host}, payload_hash, stamp
        )
        signed["Authorization"] = (
            f"AWS4-HMAC-SHA256 Credential={self.access_key}/{self._scope(stamp)}, "
            f"SignedHeaders={names}, Signature={signature}"
        )
        return signed

    def address(
        self, method: str, host: str, path: str, query: Mapping[str, str], seconds: int,
        now: datetime,
    ) -> str:  # fmt: skip
        """The path and query of an address that works without other credentials for
        ``seconds``."""
        stamp = now.strftime("%Y%m%dT%H%M%SZ")
        text = _query({
            **query, "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
            "X-Amz-Credential": f"{self.access_key}/{self._scope(stamp)}",
            "X-Amz-Date": stamp, "X-Amz-Expires": str(seconds), "X-Amz-SignedHeaders": "host",
        })  # fmt: skip
        _names, signature = self._sign(method, path, text, {"host": host}, UNSIGNED, stamp)
        return f"{path}?{text}&X-Amz-Signature={signature}"

    def _scope(self, stamp: str) -> str:
        return f"{stamp[:8]}/{self.region}/{self.service}/aws4_request"

    def _sign(
        self, method: str, path: str, query: str, headers: Mapping[str, str], payload_hash: str,
        stamp: str,
    ) -> tuple[str, str]:  # fmt: skip
        lines = sorted((name.lower(), " ".join(value.split())) for name, value in headers.items())
        names = ";".join(name for name, _value in lines)
        listed = "".join(f"{name}:{value}\n" for name, value in lines)
        request = "\n".join([method, path, query, listed, names, payload_hash])
        text = "\n".join([
            "AWS4-HMAC-SHA256", stamp, self._scope(stamp),
            hashlib.sha256(request.encode()).hexdigest(),
        ])  # fmt: skip
        key = f"AWS4{self.secret_key}".encode()
        for part in (stamp[:8], self.region, self.service, "aws4_request"):
            key = hmac.new(key, part.encode(), hashlib.sha256).digest()
        return names, hmac.new(key, text.encode(), hashlib.sha256).hexdigest()


def _query(values: Mapping[str, str]) -> str:
    pairs = sorted((quote(k, safe="-_.~"), quote(v, safe="-_.~")) for k, v in values.items())
    return "&".join(f"{key}={value}" for key, value in pairs)


class Bucket:
    """One bucket and who may use it; shared by the stores of all databases. Thread-safe."""

    def __init__(
        self,
        name: str,
        *,
        endpoint: str = "",
        public_endpoint: str = "",
        region: str = "us-east-1",
        access_key: str = "",
        secret_key: str = "",
        client: httpx.Client | None = None,
    ) -> None:
        self.name = name
        self.endpoint = (endpoint or f"https://s3.{region}.amazonaws.com").rstrip("/")
        self.public_endpoint = (public_endpoint or self.endpoint).rstrip("/")
        self.signer = Signer(access_key, secret_key, region)
        self._client = client or httpx.Client(
            timeout=httpx.Timeout(60.0, connect=5.0),
            limits=httpx.Limits(max_connections=64, max_keepalive_connections=16),
        )

    def __repr__(self) -> str:
        return f"Bucket({self.name!r} at {self.endpoint})"

    def close(self) -> None:
        self._client.close()

    def _path(self, endpoint: str, key: str) -> tuple[str, str]:
        parts = urlsplit(endpoint)
        path = f"{parts.path}/{self.name}" + (f"/{key}" if key else "")
        return parts.netloc, quote(path, safe="/-_.~")

    def request(
        self,
        method: str,
        key: str = "",
        *,
        query: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        body: BinaryIO | bytes | None = None,
        payload_hash: str = EMPTY,
        size: int = 0,
        stream: bool = False,
        accept: tuple[int, ...] = (200,),
    ) -> httpx.Response:
        """Send a signed request and return its answer when the status is one of ``accept``;
        otherwise raise :class:`StoreError`. What may pass (no connection, an overloaded
        service) is tried again."""
        host, path = self._path(self.endpoint, key)
        base = self.endpoint[: len(self.endpoint) - len(urlsplit(self.endpoint).path)]
        text = _query(query or {})
        url = f"{base}{path}{'?' + text if text else ''}"
        extra = dict(headers or {})
        if body is not None:
            extra["content-length"] = str(size)
        problem = ""
        for attempt in range(TRIES):
            if attempt:
                time.sleep(random.uniform(0.5, 1.0) * 0.2 * 4 ** (attempt - 1))
            signed = self.signer.headers(
                method, host, path, query or {}, extra, payload_hash, datetime.now(UTC)
            )
            content: Any = body
            if body is not None and not isinstance(body, bytes):
                body.seek(0)
                content = _chunks(body)
            try:
                response = self._client.send(
                    self._client.build_request(method, url, headers=signed, content=content),
                    stream=stream,
                )
            except httpx.TransportError as exc:
                problem = str(exc) or type(exc).__name__
                continue
            if response.status_code in accept:
                return response
            with closing(response):
                response.read()
            problem = _problem(response)
            if response.status_code < 500 and response.status_code != 429:
                break
        raise StoreError(f"the bucket {self.name}: {problem}")

    def create(self) -> bool:
        """Create the bucket when it does not exist; returns whether it did not."""
        if self.request("HEAD", accept=(200, 404)).status_code == 200:
            return False
        self.request("PUT", accept=(200, 201, 204, 409))
        return True

    def signed_address(self, key: str, seconds: int, answer: Mapping[str, str]) -> str:
        """An address a browser can read ``key`` at for ``seconds``; ``answer`` are the
        ``response-…`` parameters (type and file name of the answer)."""
        host, path = self._path(self.public_endpoint, key)
        base = f"{urlsplit(self.public_endpoint).scheme}://{host}"
        return base + self.signer.address("GET", host, path, answer, seconds, datetime.now(UTC))


def _chunks(stream: BinaryIO) -> Iterator[bytes]:
    while chunk := stream.read(CHUNK):
        yield chunk


def _problem(response: httpx.Response) -> str:
    """What an error answer says, on one line."""
    try:
        root = ElementTree.fromstring(response.content)
        found = {child.tag.rsplit("}", 1)[-1]: (child.text or "").strip() for child in root}
    except ElementTree.ParseError:
        found = {}
    text = ": ".join(part for part in (found.get("Code"), found.get("Message")) if part)
    return f"HTTP {response.status_code} {text}".strip()


class BucketStore:
    """The files of one database in ``bucket``, under ``prefix``. The same calls as
    :class:`modora.tools.filestore.FileStore`, but for :meth:`FileStore.path`."""

    def __init__(self, bucket: Bucket, prefix: str) -> None:
        self.bucket = bucket
        self.prefix = prefix.strip("/")

    def __repr__(self) -> str:
        return f"s3://{self.bucket.name}/{self.prefix}"

    def key(self, relative: str) -> str:
        if not RELATIVE.match(relative):
            raise ValueError(f"invalid file store path: {relative!r}")
        return f"{self.prefix}/{relative}" if self.prefix else relative

    # ------------------------------------------------------------ writing
    def write(self, content: bytes) -> str:
        """Store ``content``; returns its path (``ab/abcdef…``)."""
        digest = checksum(content)
        return self._put(digest, content, len(content))

    def write_stream(self, stream: BinaryIO, chunk_size: int = CHUNK) -> tuple[str, int, str]:
        """Store the content of a binary file object without loading it in memory; returns
        ``(relative path, size, checksum)``. It is read twice: its hash is its name."""
        if not stream.seekable():
            with tempfile.TemporaryFile() as copy:
                while chunk := stream.read(chunk_size):
                    copy.write(chunk)
                copy.seek(0)
                return self.write_stream(copy, chunk_size)
        begin = stream.tell()
        digest = hashlib.sha256()
        size = 0
        while chunk := stream.read(chunk_size):
            digest.update(chunk)
            size += len(chunk)
        stream.seek(begin)
        body = _From(stream, begin)
        return self._put(digest.hexdigest(), body, size), size, digest.hexdigest()

    def _put(self, digest: str, body: Any, size: int) -> str:
        relative = f"{digest[:2]}/{digest}"
        age = self._age(relative)
        if age is None or age > FRESH:
            self.bucket.request(
                "PUT", self.key(relative), body=body, payload_hash=digest, size=size,
                accept=(200, 201, 204),
            )  # fmt: skip
        return relative

    # ------------------------------------------------------------ reading
    def _age(self, relative: str) -> float | None:
        """Seconds since an object was written, by the clock of the service; ``None`` when it
        is missing."""
        response = self.bucket.request("HEAD", self.key(relative), accept=(200, 404))
        if response.status_code == 404:
            return None
        try:
            now = parsedate_to_datetime(response.headers["date"])
            return (now - parsedate_to_datetime(response.headers["last-modified"])).total_seconds()
        except (KeyError, ValueError, TypeError):
            return float("inf")

    def exists(self, relative: str) -> bool:
        return self._age(relative) is not None

    def read(self, relative: str) -> bytes | None:
        """The content of a stored file, or ``None`` when it is missing."""
        response = self.bucket.request("GET", self.key(relative), accept=(200, 404))
        return None if response.status_code == 404 else response.content

    def open(self, relative: str, byte_range: str | None = None) -> httpx.Response | None:
        """The open answer with a stored file (or the part an HTTP ``Range`` header names), to be
        read with ``iter_raw()`` and closed; ``None`` when the file is missing. A range the file
        does not have gives the status 416."""
        response = self.bucket.request(
            "GET", self.key(relative), stream=True, accept=(200, 206, 404, 416),
            headers={"range": byte_range} if byte_range else None,
        )  # fmt: skip
        if response.status_code == 404:
            response.close()
            return None
        return response

    @contextmanager
    def reading(self, relative: str) -> Iterator[Iterator[bytes] | None]:
        """The chunks of a stored file in the block (``None`` when it is missing)."""
        response = self.open(relative)
        if response is None:
            yield None
            return
        with closing(response):
            yield response.iter_raw(CHUNK)

    def signed_address(self, relative: str, seconds: int, answer: Mapping[str, str]) -> str:
        """An address that gives the file to who has it, for ``seconds``."""
        return self.bucket.signed_address(self.key(relative), seconds, answer)

    # ------------------------------------------------------------ all of them
    def _listed(self) -> Iterator[tuple[str, datetime]]:
        start = f"{self.prefix}/" if self.prefix else ""
        query = {"list-type": "2", "prefix": start}
        while True:
            response = self.bucket.request("GET", query=query)
            root = ElementTree.fromstring(response.content)
            space = root.tag[: root.tag.index("}") + 1] if "}" in root.tag else ""
            for item in root.iter(f"{space}Contents"):
                relative = (item.findtext(f"{space}Key") or "").removeprefix(start)
                if RELATIVE.match(relative):
                    when = item.findtext(f"{space}LastModified") or ""
                    yield relative, datetime.fromisoformat(when)
            token = root.findtext(f"{space}NextContinuationToken")
            if root.findtext(f"{space}IsTruncated") != "true" or not token:
                return
            query["continuation-token"] = token

    def files(self) -> Iterable[str]:
        """Relative paths of every stored file."""
        for relative, _when in self._listed():
            yield relative

    def remove(self, relative: str) -> None:
        self.bucket.request("DELETE", self.key(relative), accept=(200, 204, 404))

    def remove_all(self) -> int:
        """Delete every file of the store; returns how many."""
        count = 0
        for relative in list(self.files()):
            self.remove(relative)
            count += 1
        return count

    def collect_garbage(self, referenced: Iterable[str], grace_seconds: float = 3600) -> list[str]:
        """Delete the files not in ``referenced`` and older than ``grace_seconds``; returns
        their relative paths."""
        keep = set(referenced)
        now = datetime.now(UTC)
        removed = []
        for relative, when in list(self._listed()):
            if relative in keep or (now - when).total_seconds() < min(grace_seconds, 60):
                continue
            # by the clock of the service, and as it is now: it may have been written again
            age = self._age(relative)
            if age is not None and age >= grace_seconds:
                self.remove(relative)
                removed.append(relative)
        return removed


class _From:
    """A file object whose start is where it was (a try begins there again)."""

    def __init__(self, stream: BinaryIO, begin: int) -> None:
        self._stream = stream
        self._begin = begin

    def seek(self, _offset: int) -> int:
        return self._stream.seek(self._begin)

    def read(self, size: int = -1) -> bytes:
        return self._stream.read(size)
