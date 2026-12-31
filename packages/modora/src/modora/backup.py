# SPDX-License-Identifier: Apache-2.0
"""Backups: archives (:mod:`modora.modules.archive`) of one database with its files, in a folder
or a bucket, and the proof that one can be restored.

Where they go is a matter of the server (``backup_to``); when, and how many are kept, of each
database (``sys.backup``)."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import tempfile
import uuid
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from modora.tools import json as fast_json
from modora.tools.filestore import CHUNK, Storage, StoreError, store_name

if TYPE_CHECKING:
    from modora.modules.loader import Loader
    from modora.tools.bucket import Bucket

__all__ = ["BackupFile", "Place", "Report", "fetch", "make", "place_of", "prune", "verify"]

_logger = logging.getLogger(__name__)
_STAMP = "%Y%m%d-%H%M%S"
MEMBER = re.compile(r"^filestore/([0-9a-f]{2}/([0-9a-f]{64}))$")


@dataclass(frozen=True)
class BackupFile:
    name: str
    date: datetime
    """When it was begun (UTC, naive like the times of records)."""
    size: int
    scheduled: bool
    """Those made by hand (``…-manual.zip``) stay until somebody removes them."""


class Place(Protocol):
    """Where the backups of one database are."""

    def files(self) -> list[tuple[str, int]]:
        """Names and sizes of everything there."""
        ...

    def receive(self, name: str) -> Any:
        """A context with the path of a file to write, which is there under ``name`` when the
        block ends without an error, and complete."""
        ...

    def reading(self, name: str) -> Any:
        """A context with the path of a file to read."""
        ...

    def remove(self, name: str) -> None: ...


class FolderPlace:
    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def __str__(self) -> str:
        return str(self.folder)

    def files(self) -> list[tuple[str, int]]:
        if not self.folder.is_dir():
            return []
        return [(f.name, f.stat().st_size) for f in self.folder.iterdir() if f.is_file()]

    @contextmanager
    def receive(self, name: str) -> Iterator[Path]:
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)  # it holds everything
        path = self.folder / f".{name}.part"
        try:
            path.touch(mode=0o600)
            yield path
            with path.open("rb+") as file:
                os.fsync(file.fileno())
            path.replace(self.folder / name)
        finally:
            path.unlink(missing_ok=True)

    @contextmanager
    def reading(self, name: str) -> Iterator[Path]:
        path = self.folder / name
        if not path.is_file():
            raise FileNotFoundError(f"there is no backup {name} in {self}")
        yield path

    def remove(self, name: str) -> None:
        (self.folder / name).unlink(missing_ok=True)


class BucketPlace:
    def __init__(self, bucket: Bucket, prefix: str) -> None:
        self.bucket, self.prefix = bucket, prefix

    def __str__(self) -> str:
        return f"s3://{self.bucket.name}/{self.prefix}"

    def files(self) -> list[tuple[str, int]]:
        return [(name, size) for name, size, _when in self.bucket.listed(f"{self.prefix}/")]

    @contextmanager
    def receive(self, name: str) -> Iterator[Path]:
        with tempfile.TemporaryDirectory(prefix="modora-backup-") as folder:
            path = Path(folder, name)
            yield path
            self.bucket.upload(f"{self.prefix}/{name}", path)

    @contextmanager
    def reading(self, name: str) -> Iterator[Path]:
        with tempfile.TemporaryDirectory(prefix="modora-backup-") as folder:
            path = Path(folder, name)
            if not self.bucket.download(f"{self.prefix}/{name}", path):
                raise FileNotFoundError(f"there is no backup {name} in {self}")
            yield path

    def remove(self, name: str) -> None:
        self.bucket.request("DELETE", f"{self.prefix}/{name}", accept=(200, 204, 404))


def place_of(storage: Storage, database: Any) -> FolderPlace | BucketPlace:
    """Where the backups of ``database`` are: ``backup_to``, or a folder of the data folder; in
    either a folder for each database."""
    name = store_name(database)
    where = storage.backup_to
    if where.startswith("s3://"):
        there = storage.at(where)
        return BucketPlace(there.bucket, f"{there.prefix}/{name}".lstrip("/"))
    if not where and storage.data_dir is None:
        raise StoreError("there is no folder for backups: set backup_to")
    return FolderPlace((Path(where) if where else Path(storage.data_dir or "", "backups")) / name)


# ---------------------------------------------------------------- making and keeping


def files(loader: Loader) -> list[BackupFile]:
    """The backups of the database of ``loader``, the newest first."""
    pattern = re.compile(
        rf"^{re.escape(store_name(loader.database))}-(\d{{8}}-\d{{6}})(-manual)?\.zip$"
    )
    found = []
    for name, size in place_of(loader.storage, loader.database).files():
        match = pattern.match(name)
        if match:
            date = datetime.strptime(match[1], _STAMP)
            found.append(BackupFile(name, date, size, not match[2]))
    return sorted(found, key=lambda file: (file.date, file.name), reverse=True)


def make(loader: Loader, *, scheduled: bool = False) -> BackupFile:
    """Back up the database of ``loader`` with its files, as they are at one moment."""
    from modora.modules.archive import dump

    now = datetime.now(UTC).replace(microsecond=0, tzinfo=None)
    name = (
        f"{store_name(loader.database)}-{now.strftime(_STAMP)}{'' if scheduled else '-manual'}.zip"
    )
    with place_of(loader.storage, loader.database).receive(name) as path:
        dump(loader, path)
        size = path.stat().st_size
    return BackupFile(name, now, size, scheduled)


def prune(loader: Loader, keep: int) -> list[str]:
    """Remove all but the newest ``keep`` scheduled backups; returns the names of the others."""
    place = place_of(loader.storage, loader.database)
    old = [file.name for file in files(loader) if file.scheduled][max(keep, 1) :]
    for name in old:
        place.remove(name)
    return old


@contextmanager
def fetch(loader: Loader, name: str | None = None) -> Iterator[tuple[str, Path]]:
    """The name and path of a backup (default: the newest) in the block."""
    if name is None:
        there = files(loader)
        if not there:
            raise FileNotFoundError(f"there is no backup of {loader.database.name}")
        name = there[0].name
    if Path(name).name != name or name.startswith("."):
        raise ValueError(f"{name!r} is not the name of a backup")
    with place_of(loader.storage, loader.database).reading(name) as path:
        yield name, path


# ---------------------------------------------------------------- the proof


@dataclass
class Report:
    """What :func:`verify` found."""

    name: str
    tables: int = 0
    rows: int = 0
    files: int = 0
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def verify(loader: Loader, name: str | None = None) -> Report:
    """Restore a backup of the database (default: the newest) into a scratch database next to it,
    and compare every row and file with what the backup holds. The scratch database is dropped;
    servers and job workers never open it."""
    from sqlalchemy.engine import make_url

    from modora.db.manage import SCRATCH, create_database, drop_database
    from modora.modules.archive import ArchiveError, load, read_manifest
    from modora.modules.loader import Loader

    with fetch(loader, name) as (name, path), tempfile.TemporaryDirectory() as folder:
        report = Report(name)
        try:
            manifest = read_manifest(path)
        except ArchiveError as exc:
            report.problems.append(str(exc))
            return report
        scratch = f"{SCRATCH}{uuid.uuid4().hex[:12]}"
        url = make_url(loader.database.url)
        if url.get_backend_name() == "sqlite":
            url = url.set(database=str(Path(folder, f"{scratch}.db")))
        else:
            url = url.set(database=scratch, query={})
        address = url.render_as_string(hide_password=False)
        create_database(address)
        copy: Loader | None = None
        try:
            copy = Loader(address, addons_path=loader.addons_path, storage=Storage(folder))
            load(copy, path)
            _compare(copy, path, manifest, report)
        except (ArchiveError, zipfile.BadZipFile) as exc:
            report.problems.append(str(exc))
        finally:
            if copy is not None:
                copy.database.dispose()
            drop_database(address)
    return report


def _compare(copy: Loader, path: Path, manifest: dict[str, Any], report: Report) -> None:
    from modora.modules.archive import table_lines

    registry = copy.stored_registry()
    wanted: set[str] = set()
    with zipfile.ZipFile(path) as archive, registry.cursor() as cr:
        for name in manifest["tables"]:
            table = registry.metadata.tables.get(name)
            if table is None:
                report.problems.append(f"{name}: the installed modules have no such table")
                continue
            restored = table_lines(cr, table, wanted)
            with archive.open(f"tables/{name}.jsonl") as saved:
                rows, different = _different(saved, restored)
            report.tables += 1
            report.rows += rows
            if different:
                report.problems.append(f"{name}: {different}")
        held = set()
        for member in archive.namelist():
            match = MEMBER.match(member)
            if match:
                held.add(match[1])
                digest = hashlib.sha256()
                with archive.open(member) as content:
                    while chunk := content.read(CHUNK):
                        digest.update(chunk)
                if digest.hexdigest() != match[2]:
                    report.problems.append(f"{member} is damaged")
        report.files = len(held)
        missing = len(wanted - held)
        if missing:
            report.problems.append(
                f"{missing} files were missing from the file store when the backup was made"
            )


def _different(saved: Any, restored: Iterator[bytes]) -> tuple[int, str]:
    """The rows compared and the first difference, over the columns both have."""
    before, after = fast_json.loads(saved.readline()), fast_json.loads(next(restored))
    shared = [name for name in before if name in after]
    left = [before.index(name) for name in shared]
    right = [after.index(name) for name in shared]
    same = before == after
    count = 0
    for line in saved:
        count += 1
        other = next(restored, None)
        if other is None:
            return count, f"row {count} and those after it are missing"
        if same and line == other:
            continue
        one, two = fast_json.loads(line), fast_json.loads(other)
        if [one[i] for i in left] != [two[i] for i in right]:
            return count, f"row {count} is not what was saved"
    if next(restored, None) is not None:
        return count, "there are more rows than were saved"
    return count, ""
