# SPDX-License-Identifier: Apache-2.0
"""A content-addressed file store for attachments.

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
import tempfile
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any, BinaryIO

__all__ = ["FileStore", "checksum", "store_dir"]

_RELATIVE = re.compile(r"^[0-9a-f]{2}/[0-9a-f]{64}$")


def store_dir(data_dir: str | os.PathLike[str], database: Any) -> Path:
    """The file store folder of ``database`` (a :class:`~modora.db.Database`) under
    ``data_dir``: ``<data_dir>/filestore/<name>`` (``<name>.<schema>`` for a PostgreSQL schema)."""
    name = database.name if not database.schema else f"{database.name}.{database.schema}"
    return Path(data_dir) / "filestore" / name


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
        if not _RELATIVE.match(relative):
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

    def write_stream(self, stream: BinaryIO, chunk_size: int = 1 << 20) -> tuple[str, int, str]:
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

    def read(self, relative: str) -> bytes | None:
        """The content of a stored file, or ``None`` when it is missing."""
        try:
            return self.path(relative).read_bytes()
        except FileNotFoundError:
            return None

    def files(self) -> Iterable[str]:
        """Relative paths of every stored file."""
        if not self.root.is_dir():
            return
        for folder in sorted(self.root.iterdir()):
            if not folder.is_dir() or len(folder.name) != 2:
                continue
            for file in sorted(folder.iterdir()):
                relative = f"{folder.name}/{file.name}"
                if _RELATIVE.match(relative):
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
