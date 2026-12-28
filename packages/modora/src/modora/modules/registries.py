# SPDX-License-Identifier: Apache-2.0
"""One registry per database, shared by the threads of a process.

A registry is built on first use. Every module operation bumps the database's registry
sequence (``sys_registry_signal``); :meth:`Registries.get` compares it with the sequence the
registry was built at (one small query) and rebuilds when another process installed, upgraded
or uninstalled modules.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from modora.db import Database
from modora.modules.loader import DatabaseOutdated, Loader, read_sequence
from modora.orm.registry import Registry
from modora.tools.filestore import Storage

__all__ = ["Registries"]

_logger = logging.getLogger(__name__)


class Registries:
    """Registries by database URL, thread-safe."""

    def __init__(
        self,
        *,
        addons_path: Iterable[str | Path] = (),
        data_dir: str | Path | None = None,
        allow_scripts: bool = False,
        storage: Storage | None = None,
        pool: Mapping[str, Any] | None = None,
    ) -> None:
        self.addons_path = tuple(addons_path)
        self.data_dir = data_dir
        self.allow_scripts = allow_scripts
        self.storage = storage or Storage(data_dir)
        self.pool = dict(pool or {})
        """Connection pool arguments of the databases opened by URL."""
        self.on_open: Callable[[Database], None] | None = None
        """Called with each database when it is opened."""
        self.on_close: Callable[[Database], None] | None = None
        """Called with each database that is unloaded."""
        self._lock = threading.Lock()
        self._db_locks: dict[str, threading.Lock] = {}
        self._loaders: dict[str, Loader] = {}
        self._registries: dict[str, Registry] = {}
        self._outdated: dict[str, DatabaseOutdated] = {}

    def loader(self, database: str | Database) -> Loader:
        """The loader of a database (created once)."""
        key = _key(database)
        with self._lock:
            loader = self._loaders.get(key)
            if loader is None:
                if isinstance(database, str):
                    database = Database(database, **self.pool)
                if self.on_open is not None:
                    self.on_open(database)
                loader = Loader(database, addons_path=self.addons_path, data_dir=self.data_dir,
                                allow_scripts=self.allow_scripts,
                                storage=self.storage)  # fmt: skip
                self._loaders[key] = loader
                self._db_locks[key] = threading.Lock()
            return loader

    def get(self, database: str | Database) -> Registry:
        """The up-to-date registry of ``database``. Raises
        :class:`~modora.modules.DatabaseOutdated` until a database older than the code is
        upgraded; that is logged once, and asking again costs one small query."""
        loader = self.loader(database)
        key = _key(database)
        registry = self._registries.get(key)
        if registry is not None and self._current(loader, registry):
            return registry  # the common case: no lock, so requests do not queue on it
        with self._db_locks.setdefault(key, threading.Lock()):
            registry = self._registries.get(key)
            if registry is not None and self._current(loader, registry):
                return registry  # another thread rebuilt it meanwhile
            outdated = self._outdated.get(key)
            if outdated is not None:
                with loader.database.cursor() as cr:
                    if read_sequence(cr) == outdated.sequence:
                        raise outdated.with_traceback(None)
            try:
                registry = loader.registry()
            except DatabaseOutdated as exc:
                self._registries.pop(key, None)
                self._outdated[key] = exc
                _logger.error("%s", exc)
                raise
            self._outdated.pop(key, None)
            self._registries[key] = registry
            return registry

    def peek(self, database: str | Database) -> Registry | None:
        """The registry of ``database`` built last, without checking that it is up to date
        (``None`` when none was built yet). The caller checks the registry sequence itself,
        e.g. in the transaction it opens anyway (the HTTP server does)."""
        return self._registries.get(_key(database))

    @staticmethod
    def _current(loader: Loader, registry: Registry) -> bool:
        with loader.database.cursor() as cr:
            return read_sequence(cr) == registry.sequence

    def databases(self) -> list[Database]:
        """The databases opened so far."""
        with self._lock:
            return [loader.database for loader in self._loaders.values()]

    def close(self) -> None:
        """Forget every registry and close their connection pools."""
        with self._lock:
            loaders = list(self._loaders.values())
            self._registries.clear()
            self._outdated.clear()
            self._loaders.clear()
            self._db_locks.clear()
        for loader in loaders:
            loader.database.dispose()

    def discard(self, database: str | Database) -> None:
        """Forget the registry of ``database`` (rebuilt on next use) and close its pool."""
        key = _key(database)
        with self._lock:
            self._registries.pop(key, None)
            self._outdated.pop(key, None)
            loader = self._loaders.pop(key, None)
            self._db_locks.pop(key, None)
        if loader is not None:
            if self.on_close is not None:
                self.on_close(loader.database)
            loader.database.dispose()


def _key(database: str | Database) -> str:
    if isinstance(database, Database):
        url = database.url.render_as_string(hide_password=False)
        return f"{url}#{database.schema}" if database.schema else url
    return database
