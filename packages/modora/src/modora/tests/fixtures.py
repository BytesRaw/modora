# SPDX-License-Identifier: Apache-2.0
"""Pytest plugin with database fixtures for Modora and addon test suites.

Enable it in a ``conftest.py`` with ``pytest_plugins = ["modora.tests.fixtures"]``.

Backend selection:

* default: SQLite files in pytest's temporary folder;
* ``--db=pg`` or ``MODORA_TEST_DB=pg``: PostgreSQL at ``MODORA_TEST_PG_URL``
  (``postgresql://modora:modora@localhost:5432/modora_test``). Every database a test asks for
  is a fresh schema in that database, dropped afterwards, so tests can run in parallel.

Tests marked ``@pytest.mark.pg`` are skipped unless ``MODORA_TEST_PG_URL`` is set; tests marked
``@pytest.mark.sqlite_only`` are skipped on PostgreSQL.

Fixtures: ``db_kind``, ``db_url``, ``pg_url``, ``new_database`` (a context-manager factory),
``database`` (one per test), ``install_modules`` (a fresh database with modules installed) and
``bucket_storage`` (a file store in a bucket: of the S3-compatible service at
``MODORA_TEST_S3_URL``, ``http://<access key>:<secret key>@localhost:8333``, else of
:class:`modora.tests.s3.S3Server`).

Test files inside an addon folder (one holding ``__manifest__.py``) are imported as
``modora.addons.<name>.…``, whatever the folders above the addon are called, so the addon's
code is never imported a second time under another name.
"""

from __future__ import annotations

import importlib
import os
import uuid
from collections.abc import Callable, Iterable, Iterator
from contextlib import AbstractContextManager, contextmanager, suppress
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import pytest

from modora.db import Database
from modora.orm import Registry
from modora.tools import sql

if TYPE_CHECKING:
    from modora.tools.filestore import Storage

__all__ = ["DB_KIND_ENV", "PG_URL_ENV", "S3_URL_ENV"]

S3_URL_ENV = "MODORA_TEST_S3_URL"

PG_URL_ENV = "MODORA_TEST_PG_URL"
DB_KIND_ENV = "MODORA_TEST_DB"

DatabaseFactory = Callable[[], AbstractContextManager[Database]]
_ADDON_DATABASES = pytest.StashKey["_AddonDatabases"]()


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--db",
        choices=("sqlite", "pg"),
        default=os.environ.get(DB_KIND_ENV, "sqlite"),
        help=f"database backend for DB tests (default: ${DB_KIND_ENV} or sqlite)",
    )


def pytest_configure(config: pytest.Config) -> None:
    # calling another service while holding a database connection fails the test
    config.addinivalue_line("filterwarnings", "error::modora.db.ConnectionHeld")
    if config.getoption("--db") == "pg" and not os.environ.get(PG_URL_ENV):
        raise pytest.UsageError(f"--db=pg requires {PG_URL_ENV} to be set")
    from modora.config import Config
    from modora.modules.discovery import setup_addons_path
    from modora.tests.case import registry_provider

    # addon test modules (<addon>/tests) import as modora.addons.<name>.tests
    setup_addons_path(Config.load().addons_path)
    databases = _AddonDatabases(str(config.getoption("--db")))
    config.stash[_ADDON_DATABASES] = databases
    registry_provider.set(databases.get)


def pytest_unconfigure(config: pytest.Config) -> None:
    databases = config.stash.get(_ADDON_DATABASES, None)
    if databases is not None:
        databases.close()


class _AddonDatabases:
    """Databases for ``TransactionCase`` classes run by pytest: one per addon and session,
    with the addon and its demo data installed (on the session's backend)."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.registries: dict[str, Registry] = {}
        self.cleanups: list[Callable[[], None]] = []

    def get(self, module: str | None) -> Registry:
        import shutil
        import tempfile

        from modora.modules import Loader

        name = module or "base"
        registry = self.registries.get(name)
        if registry is not None:
            return registry
        folder = Path(tempfile.mkdtemp(prefix=f"modora-{name}-"))
        self.cleanups.append(lambda: shutil.rmtree(folder, ignore_errors=True))
        if self.kind == "pg":
            url = os.environ[PG_URL_ENV]
            schema = f"t_{uuid.uuid4().hex[:16]}"
            admin = Database(url)
            with admin.cursor() as cr:
                cr.execute(sql(f"CREATE SCHEMA {schema}"))
            db = Database(url, schema=schema)

            def drop() -> None:
                db.dispose()
                drop_schema(admin, schema)
                admin.dispose()

            self.cleanups.append(drop)
        else:
            db = Database(f"sqlite:///{(folder / 'test.db').as_posix()}")
            self.cleanups.append(db.dispose)
        from modora.config import Config

        addons_path = Config.load().addons_path  # MODORA_ADDONS_PATH, modora.conf
        loader = Loader(db, addons_path=addons_path, data_dir=folder / "data", with_demo=True)
        registry = loader.init([name])
        self.registries[name] = registry
        return registry

    def close(self) -> None:
        for cleanup in reversed(self.cleanups):
            with suppress(Exception):  # best effort at the end of the session
                cleanup()
        self.cleanups.clear()
        self.registries.clear()


@pytest.hookimpl(tryfirst=True)
def pytest_collect_directory(path: Path, parent: pytest.Collector) -> pytest.Collector | None:
    if _addon_module_name(path / "__init__.py") is None:
        return None
    return _AddonPackage.from_parent(parent, path=path)


@pytest.hookimpl(tryfirst=True)
def pytest_pycollect_makemodule(
    module_path: Path, parent: pytest.Collector
) -> pytest.Module | None:
    if module_path.name == "__init__.py" or _addon_module_name(module_path) is None:
        return None
    return _AddonTestModule.from_parent(parent, path=module_path)


def _addon_module_name(path: Path) -> str | None:
    """``modora.addons.<name>.tests.test_x`` for ``<addon folder>/tests/test_x.py`` (and
    ``modora.addons.<name>.tests`` for its ``__init__.py``), or ``None`` when ``path`` is not a
    module of an addon folder's packages."""
    from modora.modules.manifest import MANIFEST_FILE

    if not path.is_file():
        return None
    parts = [] if path.name == "__init__.py" else [path.stem]
    folder = path.parent
    while (folder / "__init__.py").is_file():
        if (folder / MANIFEST_FILE).is_file():
            return ".".join(["modora", "addons", folder.name, *reversed(parts)])
        parts.append(folder.name)
        folder = folder.parent
    return None


def _import_addon_file(node: pytest.Collector, path: Path) -> ModuleType:
    """Import ``path``, a module of an addon, under the addon's package name.

    Pytest names a module after the folders it sits in, which gives ``shop.tests.test_order``
    for ``addons/shop/tests/test_order.py`` (and ``shop`` for the addon's ``__init__.py``):
    importing those would run the addon's code again as a package ``shop``, with models that
    belong to no addon.
    """
    name = _addon_module_name(path)
    assert name is not None
    addon = ".".join(name.split(".")[:3])
    try:
        module = importlib.import_module(name)
    except ModuleNotFoundError as exc:
        if exc.name not in (addon, "modora.addons"):
            raise
        raise node.CollectError(
            f"{path} belongs to the addon {addon}, which cannot be imported: add the folder "
            "holding the addon to the addons path (MODORA_ADDONS_PATH)"
        ) from None
    found = Path(module.__file__ or "").resolve()
    if found != path.resolve():
        raise node.CollectError(
            f"{path} belongs to the addon {addon}, but that name imports {found}: put the "
            "folder holding the addon first in the addons path (MODORA_ADDONS_PATH)"
        )
    return module


class _AddonPackage(pytest.Package):
    """A package of an addon folder: its ``__init__.py`` is imported under the addon's name."""

    def setup(self) -> None:
        module = _import_addon_file(self, self.path / "__init__.py")
        for names, register in (
            (("setUpModule", "setup_module"), lambda call: call()),
            (("tearDownModule", "teardown_module"), self.addfinalizer),
        ):
            func = next(
                (getattr(module, n) for n in names if callable(getattr(module, n, None))), None
            )
            if func is not None:
                register(_with_optional_argument(func, module))


def _with_optional_argument(func: Callable[..., object], arg: object) -> Callable[[], object]:
    import inspect

    takes_arg = bool(inspect.signature(func).parameters)
    return (lambda: func(arg)) if takes_arg else func


class _AddonTestModule(pytest.Module):
    """A test module of an addon, imported under the addon's package name."""

    def _getobj(self) -> ModuleType:
        module = _import_addon_file(self, self.path)
        self.config.pluginmanager.consider_module(module)
        return module


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    has_pg = bool(os.environ.get(PG_URL_ENV))
    on_pg = config.getoption("--db") == "pg"
    skip_pg = pytest.mark.skip(reason=f"PostgreSQL not configured (set {PG_URL_ENV})")
    skip_sqlite_only = pytest.mark.skip(reason="SQLite-only test, running on PostgreSQL")
    for item in items:
        if "pg" in item.keywords and not has_pg:
            item.add_marker(skip_pg)
        if "sqlite_only" in item.keywords and on_pg:
            item.add_marker(skip_sqlite_only)


@pytest.fixture(scope="session")
def db_kind(pytestconfig: pytest.Config) -> str:
    """``"sqlite"`` or ``"pg"``: the backend this test session runs against."""
    return str(pytestconfig.getoption("--db"))


@pytest.fixture(scope="session")
def pg_url() -> str:
    url = os.environ.get(PG_URL_ENV)
    if not url:
        pytest.skip(f"PostgreSQL not configured (set {PG_URL_ENV})")
    return url


def drop_schema(database: Database, schema: str, at_once: int = 40) -> None:
    """Drop a schema of PostgreSQL, a few tables per transaction. A transaction holds a lock on
    everything it drops until it ends: several test processes that each dropped the hundreds of
    tables of the built-in addons at once filled the server's lock table."""
    tables = sql("SELECT tablename FROM pg_tables WHERE schemaname = :schema LIMIT :at_once")
    while True:
        with database.cursor() as cr:
            names = cr.execute(tables, {"schema": schema, "at_once": at_once}).scalars().all()
            if not names:
                cr.execute(sql(f"DROP SCHEMA {schema} CASCADE"))
                return
            listed = ", ".join(f'{schema}."{name}"' for name in names)
            cr.execute(sql(f"DROP TABLE {listed} CASCADE"))


@pytest.fixture(scope="session")
def db_url(db_kind: str, tmp_path_factory: pytest.TempPathFactory) -> str:
    """Database URL for the session's backend. SQLite uses a throw-away file."""
    if db_kind == "pg":
        return os.environ[PG_URL_ENV]
    path: Path = tmp_path_factory.mktemp("db") / "modora_test.db"
    return f"sqlite:///{path.as_posix()}"


@pytest.fixture(scope="session")
def new_database(
    db_kind: str, db_url: str, tmp_path_factory: pytest.TempPathFactory
) -> DatabaseFactory:
    """``with new_database() as db:`` gives an empty database, removed afterwards."""

    @contextmanager
    def factory() -> Iterator[Database]:
        if db_kind == "pg":
            schema = f"t_{uuid.uuid4().hex[:16]}"
            admin = Database(db_url)
            with admin.cursor() as cr:
                cr.execute(sql(f"CREATE SCHEMA {schema}"))
            db = Database(db_url, schema=schema)
            try:
                yield db
            finally:
                db.dispose()
                drop_schema(admin, schema)
                admin.dispose()
        else:
            path: Path = tmp_path_factory.mktemp("db") / "test.db"
            db = Database(f"sqlite:///{path.as_posix()}")
            try:
                yield db
            finally:
                db.dispose()

    return factory


@pytest.fixture
def database(new_database: DatabaseFactory) -> Iterator[Database]:
    """An empty database for one test."""
    with new_database() as db:
        yield db


@pytest.fixture(scope="session")
def install_modules(
    new_database: DatabaseFactory, tmp_path_factory: pytest.TempPathFactory
) -> Callable[..., AbstractContextManager[Registry]]:
    """``with install_modules("shop", with_demo=True) as registry:`` gives a fresh database
    with ``base`` and the modules installed (use it in module-scoped fixtures). Modules are
    found in ``addons_path``, by default the configured one (``MODORA_ADDONS_PATH``)."""
    from modora.config import Config
    from modora.modules import Loader

    @contextmanager
    def install(
        *modules: str, with_demo: bool = False, addons_path: Iterable[str | Path] | None = None
    ) -> Iterator[Registry]:
        paths: Iterable[str | Path] = (
            Config.load().addons_path if addons_path is None else addons_path
        )
        with new_database() as db:
            loader = Loader(
                db,
                addons_path=paths,
                data_dir=tmp_path_factory.mktemp("data"),
                with_demo=with_demo,
            )
            yield loader.init(modules)

    return install


@pytest.fixture
def bucket_storage() -> Iterator[Storage]:
    """A :class:`~modora.tools.filestore.Storage` in a bucket, empty at first."""
    from modora.tests.s3 import S3Server
    from modora.tools.filestore import Storage

    given = os.environ.get(S3_URL_ENV)
    if not given:
        with S3Server() as s3:
            storage = Storage(None, "s3://modora-test", **s3.options)
            yield storage
            storage.close()
        return
    parts = urlsplit(given)
    storage = Storage(
        None, f"s3://modora-test/{uuid.uuid4().hex}",
        endpoint=f"{parts.scheme}://{parts.netloc.rpartition('@')[2]}",
        access_key=parts.username or "", secret_key=parts.password or "",
    )  # fmt: skip
    storage.bucket.create()
    yield storage
    storage.close()
