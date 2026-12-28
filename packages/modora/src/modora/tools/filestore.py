# SPDX-License-Identifier: Apache-2.0
"""Content-addressed file stores for attachments: a folder (:class:`FileStore`), or a bucket of an
S3-compatible service (:class:`modora.tools.bucket.BucketStore`). :class:`Storage` says which one
the databases of a server use.

Files are named after the SHA-256 of their content, ``<root>/<ab>/<abcdef…>``, so identical
contents are stored once and writing is idempotent. Files are never deleted when an attachment
goes away (the transaction might roll back, or another attachment might share the content);
:meth:`FileStore.collect_garbage` removes the files no attachment refers to, once they are
older than a grace period that covers transactions still in progress.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from modora.tools.bucket import Bucket, BucketStore

__all__ = ["FileStore", "Storage", "StoreError", "check_files", "checksum", "copy_files", "store_dir",
           "store_name"]  # fmt: skip

CHUNK = 1 << 20
RELATIVE = re.compile(r"^[0-9a-f]{2}/[0-9a-f]{64}$")


class StoreError(OSError):
    """The file store cannot be used now (a bucket that does not answer or refuses)."""


def store_name(database: Any) -> str:
    """The name of the store of ``database`` (a :class:`~modora.db.Database`): the database's,
    or ``<name>.<schema>`` for a PostgreSQL schema."""
    return database.name if not database.schema else f"{database.name}.{database.schema}"


def store_dir(data_dir: str | os.PathLike[str], database: Any) -> Path:
    """The file store folder of ``database`` under ``data_dir``: ``<data_dir>/filestore/<name>``."""
    return Path(data_dir) / "filestore" / store_name(database)


class Storage:
    """Where the file stores of the databases are: under ``data_dir``, or with ``url``
    (``s3://<bucket>[/<prefix>]``) in a bucket; ``options`` are those of
    :class:`modora.tools.bucket.Bucket`. ``signed``: browsers fetch files from the bucket
    themselves, at addresses that work for a minute."""

    def __init__(
        self, data_dir: str | os.PathLike[str] | None, url: str = "", *, signed: bool = False,
        backup_to: str = "", **options: Any,
    ) -> None:  # fmt: skip
        self.data_dir = Path(data_dir) if data_dir is not None else None
        self.url = url
        self.signed = signed
        self.backup_to = backup_to
        """Where backups go (:mod:`modora.backup`): a folder or ``s3://…``; empty: a folder of
        ``data_dir``."""
        self._options = options
        self._bucket: Bucket | None = None
        self._lock = threading.Lock()
        self._name = self._prefix = ""
        if url:
            parts = urlsplit(url)
            if parts.scheme != "s3" or not parts.netloc or parts.query or parts.fragment:
                raise ValueError(f"the file store {url!r} is not s3://<bucket>[/<prefix>]")
            self._name, self._prefix = parts.netloc, parts.path.strip("/")
        if backup_to.startswith("s3://"):
            self.at(backup_to)  # is it an address?

    def at(self, url: str) -> Storage:
        """The storage at another address (empty: the folder), with the same credentials."""
        return Storage(self.data_dir, url, signed=self.signed, **self._options)

    @property
    def prefix(self) -> str:
        """The folder in the bucket (with ``url`` only)."""
        return self._prefix

    def store(self, database: Any) -> FileStore | BucketStore | None:
        """The file store of ``database`` (``None`` without a data dir or a bucket)."""
        if not self.url:
            return FileStore(store_dir(self.data_dir, database)) if self.data_dir else None
        from modora.tools.bucket import BucketStore

        prefix = f"{self._prefix}/{store_name(database)}" if self._prefix else store_name(database)
        return BucketStore(self.bucket, prefix)

    @property
    def bucket(self) -> Bucket:
        """The bucket (with ``url`` only)."""
        from modora.tools.bucket import Bucket

        with self._lock:
            if self._bucket is None:
                self._bucket = Bucket(self._name, **self._options)
            return self._bucket

    def close(self) -> None:
        with self._lock:
            if self._bucket is not None:
                self._bucket.close()
                self._bucket = None


def checksum(content: bytes) -> str:
    """Hex SHA-256 of ``content``."""
    return hashlib.sha256(content).hexdigest()


class FileStore:
    """Files of one database under ``root``."""

    def __init__(self, root: str | os.PathLike[str]) -> None:
        self.root = Path(root)

    def __repr__(self) -> str:
        return f"FileStore({str(self.root)!r})"

    def path(self, relative: str) -> Path:
        """Absolute path of a stored file (``relative`` as returned by :meth:`write`)."""
        if not RELATIVE.match(relative):
            raise ValueError(f"invalid file store path: {relative!r}")
        return self.root / relative

    def write(self, content: bytes) -> str:
        """Store ``content``; returns its path relative to the root (``ab/abcdef…``)."""
        digest = checksum(content)
        relative = f"{digest[:2]}/{digest}"
        target = self.root / relative
        if target.exists():
            os.utime(target)  # restart the garbage-collection grace period
            return relative
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".tmp-")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(content)
            os.replace(tmp, target)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return relative

    def write_stream(self, stream: BinaryIO, chunk_size: int = CHUNK) -> tuple[str, int, str]:
        """Store the content of a binary file object without loading it in memory; returns
        ``(relative path, size, checksum)``."""
        self.root.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        size = 0
        fd, tmp = tempfile.mkstemp(dir=self.root, prefix=".tmp-")
        try:
            with os.fdopen(fd, "wb") as handle:
                while chunk := stream.read(chunk_size):
                    digest.update(chunk)
                    size += len(chunk)
                    handle.write(chunk)
            hexdigest = digest.hexdigest()
            relative = f"{hexdigest[:2]}/{hexdigest}"
            target = self.root / relative
            if target.exists():
                os.utime(target)
                Path(tmp).unlink()
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                os.replace(tmp, target)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return relative, size, hexdigest

    def exists(self, relative: str) -> bool:
        return self.path(relative).is_file()

    def read(self, relative: str) -> bytes | None:
        """The content of a stored file, or ``None`` when it is missing."""
        try:
            return self.path(relative).read_bytes()
        except FileNotFoundError:
            return None

    @contextmanager
    def reading(self, relative: str) -> Iterator[Iterator[bytes] | None]:
        """The chunks of a stored file in the block (``None`` when it is missing)."""
        try:
            handle = self.path(relative).open("rb")
        except FileNotFoundError:
            yield None
            return
        with handle:
            yield iter(lambda: handle.read(CHUNK), b"")

    def remove_all(self) -> int:
        """Delete the whole store; returns how many files it had."""
        count = sum(1 for _ in self.files())
        shutil.rmtree(self.root, ignore_errors=True)
        return count

    def files(self) -> Iterable[str]:
        """Relative paths of every stored file."""
        if not self.root.is_dir():
            return
        for folder in sorted(self.root.iterdir()):
            if not folder.is_dir() or len(folder.name) != 2:
                continue
            for file in sorted(folder.iterdir()):
                relative = f"{folder.name}/{file.name}"
                if RELATIVE.match(relative):
                    yield relative

    def collect_garbage(self, referenced: Iterable[str], grace_seconds: float = 3600) -> list[str]:
        """Delete the files not in ``referenced`` and older than ``grace_seconds``; returns
        their relative paths."""
        keep = set(referenced)
        limit = time.time() - grace_seconds
        removed = []
        for relative in list(self.files()):
            if relative in keep:
                continue
            path = self.root / relative
            try:
                if path.stat().st_mtime < limit:
                    path.unlink()
                    removed.append(relative)
            except FileNotFoundError:
                continue
        return removed


def copy_files(
    source: FileStore | BucketStore,
    target: FileStore | BucketStore,
    *,
    threads: int = 8,
    progress: Callable[[int, int], Any] | None = None,
) -> tuple[int, int, list[str]]:
    """Copy the files ``target`` does not have yet from ``source``; returns how many were copied,
    how many were there already, and the names of those that are damaged in ``source`` (their
    content does not have the hash they are named after: not copied).

    A copy that was stopped goes on where it was when it is started again: a file is in a store
    whole or not at all. ``progress`` is called with the files done and all files to copy."""
    there = set(target.files())
    names = list(source.files())
    todo = [name for name in names if name not in there]
    damaged: list[str] = []
    done = 0
    lock = threading.Lock()

    def copy(name: str) -> None:
        nonlocal done
        with tempfile.SpooledTemporaryFile(max_size=8 * CHUNK) as content:
            digest = hashlib.sha256()
            with source.reading(name) as chunks:
                if chunks is None:  # removed meanwhile
                    return
                for chunk in chunks:
                    digest.update(chunk)
                    content.write(chunk)
            if digest.hexdigest() != name[3:]:
                with lock:
                    damaged.append(name)
                return
            content.seek(0)
            target.write_stream(content)  # type: ignore[arg-type]
        with lock:
            done += 1
            if progress is not None:
                progress(done, len(todo))

    with ThreadPoolExecutor(max(1, threads)) as pool:
        for work in [pool.submit(copy, name) for name in todo]:
            work.result()
    return done, len(names) - len(todo), sorted(damaged)


def check_files(
    store: FileStore | BucketStore, names: Iterable[str], *, threads: int = 8
) -> dict[str, str]:
    """Read the files ``names`` of ``store``; returns those with a problem: ``missing`` or
    ``damaged`` (the content does not have the hash the file is named after)."""

    def check(name: str) -> tuple[str, str]:
        digest = hashlib.sha256()
        with store.reading(name) as chunks:
            if chunks is None:
                return name, "missing"
            for chunk in chunks:
                digest.update(chunk)
        return name, "" if digest.hexdigest() == name[3:] else "damaged"

    with ThreadPoolExecutor(max(1, threads)) as pool:
        return {name: problem for name, problem in pool.map(check, names) if problem}
