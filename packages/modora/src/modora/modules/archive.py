# SPDX-License-Identifier: Apache-2.0
"""Portable database archives (``modora db dump`` / ``modora db load``).

An archive is a zip file holding:

* ``modora-dump.json``: format version, source dialect, installed modules and their versions;
* ``tables/<table>.jsonl``: the column names on the first line, then one JSON array per row;
* ``filestore/<ab>/<abcdef…>``: the file-store contents the dumped attachments refer to.

Loading composes the registry of the dumped modules (their code must be available), creates the
schema from it, then inserts the rows. Archives do not depend on the database kind, so a SQLite
database can be loaded into PostgreSQL and back.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import re
import zipfile
from collections.abc import Iterator
from contextlib import nullcontext
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import sqlalchemy as sa

import modora
from modora.db import Cursor
from modora.db.functions import sync_id_sequence
from modora.modules.discovery import ModuleError
from modora.modules.loader import _SIGNAL, OFF, Loader, _bump_sequence
from modora.orm.guards import sync_guards
from modora.orm.registry import Registry
from modora.orm.schema import relax_columns, sync_schema
from modora.tools import json as fast_json

__all__ = ["FORMAT", "ArchiveError", "dump", "load", "read_manifest", "table_lines"]

FORMAT = 1
MANIFEST = "modora-dump.json"
_BATCH = 1000
_FILESTORE_MEMBER = re.compile(r"^filestore/([0-9a-f]{2}/[0-9a-f]{64})$")
_logger = logging.getLogger(__name__)


class ArchiveError(ModuleError):
    """An archive is invalid or does not fit the target database."""


def _encoder(column: sa.Column[Any]) -> Any:
    kind = column.type
    if isinstance(kind, sa.LargeBinary):
        return lambda v: None if v is None else base64.b64encode(bytes(v)).decode()
    if isinstance(kind, sa.Numeric) and not isinstance(kind, sa.Float):
        return lambda v: None if v is None else str(v)
    if isinstance(kind, sa.DateTime | sa.Date):
        return lambda v: None if v is None else v.isoformat()
    return None


def _decoder(column: sa.Column[Any]) -> Any:
    kind = column.type
    if isinstance(kind, sa.LargeBinary):
        return lambda v: None if v is None else base64.b64decode(v)
    if isinstance(kind, sa.Numeric) and not isinstance(kind, sa.Float):
        return lambda v: None if v is None else Decimal(v)
    if isinstance(kind, sa.DateTime):
        return lambda v: None if v is None else datetime.fromisoformat(v)
    if isinstance(kind, sa.Date):
        return lambda v: None if v is None else date.fromisoformat(v)
    return None


def _installed_versions(cr: Cursor) -> dict[str, str]:
    table = sa.table("sys_module", sa.column("name"), sa.column("state"), sa.column("version"))
    stmt = sa.select(table.c.name, table.c.version).where(table.c.state.in_(["installed", OFF]))
    return {row.name: row.version for row in cr.execute(stmt)}


def dump(loader: Loader, target: str | Path) -> dict[str, Any]:
    """Write the database of ``loader`` to the archive ``target``; returns its manifest."""
    target = Path(target)
    registry = loader.stored_registry()  # what is switched off is kept too
    tables = sorted(registry.metadata.tables.values(), key=lambda t: t.name)
    with registry.cursor() as cr:
        modules = _installed_versions(cr)
        known = set(sa.inspect(cr.connection).get_table_names())
        known = {name for name in known if "__search" not in name}  # built again (search_index)
        extra = sorted(known - {t.name for t in tables} - {_SIGNAL.name})
        if extra:
            _logger.warning("not dumped (no model owns them): %s", ", ".join(extra))
        manifest: dict[str, Any] = {
            "format": FORMAT,
            "modora": modora.__version__,
            "dialect": cr.dialect,
            "database": loader.database.name,
            "created": datetime.now().astimezone().isoformat(timespec="seconds"),
            "modules": modules,
            "off": sorted(name for name, row in loader.installed(cr).items() if row.off),
            "tables": [table.name for table in tables],
        }
        store_paths: set[str] = set()
        target.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for table in tables:
                # force_zip64: more than 2 GB may come, which is not known before
                with archive.open(f"tables/{table.name}.jsonl", "w", force_zip64=True) as handle:
                    for line in table_lines(cr, table, store_paths):
                        handle.write(line)
            store = loader.storage.store(loader.database)
            for relative in sorted(store_paths):
                with store.reading(relative) if store else nullcontext() as chunks:
                    if chunks is None:
                        _logger.warning("file store: %s is missing, not dumped", relative)
                        continue
                    member = f"filestore/{relative}"
                    with archive.open(member, "w", force_zip64=True) as handle:
                        for chunk in chunks:
                            handle.write(chunk)
            archive.writestr(MANIFEST, fast_json.dumps(manifest, indent=True))
    return manifest


def table_lines(cr: Cursor, table: sa.Table, store_paths: set[str]) -> Iterator[bytes]:
    """A table as it is written: the column names, then a line per row. The file-store paths of
    attachments are added to ``store_paths``."""
    columns = list(table.columns)
    yield fast_json.dumps([column.name for column in columns]) + b"\n"
    encoders = [_encoder(column) for column in columns]
    store_index = (
        [c.name for c in columns].index("store_path") if table.name == "sys_attachment" else None
    )
    order = list(table.primary_key.columns)
    stmt = sa.select(*columns).order_by(*order).execution_options(yield_per=_BATCH)
    for row in cr.execute(stmt):
        values = [
            encode(value) if encode is not None else value
            for encode, value in zip(encoders, row, strict=True)
        ]
        if store_index is not None and values[store_index]:
            store_paths.add(values[store_index])
        yield fast_json.dumps(values) + b"\n"


def read_manifest(source: str | Path) -> dict[str, Any]:
    """The manifest of an archive."""
    try:
        with zipfile.ZipFile(source) as archive:
            manifest = fast_json.loads(archive.read(MANIFEST))
    except (OSError, KeyError, zipfile.BadZipFile, fast_json.JSONDecodeError) as exc:
        raise ArchiveError(f"{source}: not a Modora archive ({exc})") from None
    if manifest.get("format") != FORMAT:
        raise ArchiveError(f"{source}: unsupported archive format {manifest.get('format')!r}")
    return manifest


def load(loader: Loader, source: str | Path) -> Registry:
    """Restore the archive ``source`` into the (empty) database of ``loader``."""
    manifest = read_manifest(source)
    modules = manifest["modules"]
    missing = sorted(name for name in modules if name not in loader.addons)
    if missing:
        raise ArchiveError(f"modules of the archive are not available: {', '.join(missing)}")
    if loader.is_initialized():
        raise ArchiveError(f"database {loader.database.name!r} is not empty")
    registry = loader.build_registry(modules)
    with zipfile.ZipFile(source) as archive, registry.cursor() as cr:
        sync_schema(registry, cr, guards=False)  # rows that are final come in as they are
        if off := set(manifest.get("off", ())):
            running = loader.build_registry(set(modules) - off)
            relax_columns(registry, running, cr, guards=False)
        _SIGNAL.create(cr.connection, checkfirst=True)
        tables = registry.metadata.tables
        foreign_keys = [fk for table in tables.values() for fk in table.foreign_key_constraints]
        if cr.dialect == "postgresql":
            for fk in foreign_keys:
                cr.execute(sa.schema.DropConstraint(fk))  # type: ignore[arg-type]
        else:
            cr.execute(sa.text("PRAGMA defer_foreign_keys = ON"))
        for name in manifest["tables"]:
            table = tables.get(name)
            if table is None:
                _logger.warning("table %s of the archive has no model here, skipped", name)
                continue
            _load_table(cr, table, archive.open(f"tables/{name}.jsonl"))
        if cr.dialect == "postgresql":
            for fk in foreign_keys:
                cr.execute(sa.schema.AddConstraint(fk))  # type: ignore[arg-type]
        for table in tables.values():
            if "id" in table.c and table.c.id.primary_key and table.c.id.autoincrement is True:
                sync_id_sequence(cr, table)
        sync_guards(cr, tables.values())
        _bump_sequence(cr)
        store = loader.storage.store(loader.database)
        if store is not None:
            for member in archive.namelist():
                match = _FILESTORE_MEMBER.match(member)
                if not match:
                    continue
                content = archive.read(member)
                if hashlib.sha256(content).hexdigest() != match.group(1).split("/")[1]:
                    raise ArchiveError(f"{source}: {member} does not match its checksum")
                store.write(content)
    return loader.registry()


def _load_table(cr: Cursor, table: sa.Table, handle: Any) -> None:
    header = fast_json.loads(handle.readline())
    unknown = [name for name in header if name not in table.c]
    if unknown:
        _logger.warning("table %s: columns %s no longer exist, skipped", table.name, unknown)
    decoders = [
        (i, name, _decoder(table.c[name])) for i, name in enumerate(header) if name in table.c
    ]
    batch: list[dict[str, Any]] = []
    stmt = sa.insert(table)
    for line in handle:
        values = fast_json.loads(line)
        batch.append(
            {name: decode(values[i]) if decode else values[i] for i, name, decode in decoders}
        )
        if len(batch) >= _BATCH:
            cr.execute(stmt, batch)
            batch = []
    if batch:
        cr.execute(stmt, batch)
