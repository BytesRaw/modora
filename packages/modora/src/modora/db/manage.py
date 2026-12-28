# SPDX-License-Identifier: Apache-2.0
"""Creating, dropping and copying whole databases (``modora db …``).

Database arguments are URLs (``sqlite:///acme.db``, ``postgresql://u:p@host/acme``) or bare
names, resolved against the configured URL by :func:`resolve_url`: ``acme`` becomes
``sqlite:///<folder of the configured file>/acme.db`` or the configured PostgreSQL server's
``acme`` database.
"""

from __future__ import annotations

import re
import sqlite3
import time
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy import exc as sa_exc
from sqlalchemy.engine import URL, make_url

__all__ = [
    "copy_database",
    "create_database",
    "database_exists",
    "database_name",
    "drop_database",
    "list_databases",
    "listed_names",
    "resolve_url",
    "server_engine",
    "sqlite_path",
]

_DROP_ATTEMPTS = 40  # 10 seconds
_INSUFFICIENT_PRIVILEGE = "42501"
_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,62}$")
_SQLITE_SUFFIXES = ("", "-wal", "-shm", "-journal")


def resolve_url(configured: str, value: str | None) -> str:
    """The URL of database ``value`` (a URL or a name; ``None``: the configured database)."""
    if not value:
        return configured
    if "://" in value:
        return value
    if not _NAME.match(value):
        raise ValueError(f"invalid database name {value!r}")
    url = make_url(configured)
    if url.get_backend_name() == "sqlite":
        current = url.database
        folder = Path(current).parent if current and current != ":memory:" else Path()
        name = value if value.endswith(".db") else f"{value}.db"
        return f"sqlite:///{(folder / name).as_posix()}"
    return url.set(database=value).render_as_string(hide_password=False)


def sqlite_path(url: str | URL) -> Path | None:
    """The file of a SQLite URL (``None`` for an in-memory or a PostgreSQL database)."""
    sa_url = make_url(url) if isinstance(url, str) else url
    if sa_url.get_backend_name() != "sqlite":
        return None
    if not sa_url.database or sa_url.database == ":memory:":
        return None
    return Path(sa_url.database)


def database_name(url: str) -> str | None:
    """The name of the database a URL points to (the file stem for SQLite; ``None`` in
    memory), the name :func:`resolve_url` turns back into that URL."""
    sa_url = make_url(url)
    if sa_url.get_backend_name() == "sqlite":
        path = sqlite_path(sa_url)
        return path.name.removesuffix(".db") if path is not None else None
    return sa_url.database or None


SCRATCH = "modora_scratch_"
"""What databases begin with that exist for a moment, to try something: nobody serves them or runs
their jobs, or a restored backup would send its emails again."""


def list_databases(configured: str) -> list[str]:
    """Names of the databases next to the configured one: the ``*.db`` files of its folder
    for SQLite, the databases of the server (except templates and ``postgres``) for
    PostgreSQL. Whether they hold a Modora schema is not checked."""
    sa_url = make_url(configured)
    if sa_url.get_backend_name() == "sqlite":
        path = sqlite_path(sa_url)
        if path is None:
            return []
        folder = path.parent
        if not folder.is_dir():
            return []
        return sorted(
            f.stem for f in folder.glob("*.db")
            if f.is_file() and _NAME.match(f.stem) and not f.stem.startswith(SCRATCH)
        )  # fmt: skip
    engine = _maintenance_engine(sa_url)
    try:
        with engine.connect() as conn:
            return listed_names(conn)
    finally:
        engine.dispose()


def listed_names(conn: sa.Connection) -> list[str]:
    """The databases of the PostgreSQL server behind a connection to any of them."""
    rows = conn.execute(
        sa.text(
            "SELECT datname FROM pg_database WHERE NOT datistemplate AND datallowconn "
            "AND datname <> 'postgres' ORDER BY datname"
        )
    ).scalars()
    return [name for name in rows if _NAME.match(name) and not name.startswith(SCRATCH)]


def server_engine(url: str) -> sa.Engine:
    """An engine on the database itself that keeps no connection open."""
    sa_url = make_url(url)
    if sa_url.get_backend_name() == "postgresql":
        sa_url = sa_url.set(drivername="postgresql+psycopg")
    return sa.create_engine(sa_url, poolclass=sa.pool.NullPool)


def _pg_name(url: URL) -> str:
    name = url.database or ""
    if not _NAME.match(name):
        raise ValueError(f"invalid database name {name!r}")
    return name


def _maintenance_engine(url: URL) -> sa.Engine:
    """An autocommit engine on the server's ``postgres`` database (for CREATE/DROP DATABASE)."""
    target = url.set(drivername="postgresql+psycopg", database="postgres")
    return sa.create_engine(target, isolation_level="AUTOCOMMIT", poolclass=sa.pool.NullPool)


def _quote(engine: sa.Engine, name: str) -> str:
    return engine.dialect.identifier_preparer.quote_identifier(name)


def database_exists(url: str) -> bool:
    """Whether the database exists (for SQLite: whether the file exists)."""
    sa_url = make_url(url)
    if sa_url.get_backend_name() == "sqlite":
        path = sqlite_path(sa_url)
        return path is None or path.is_file()
    engine = _maintenance_engine(sa_url)
    try:
        with engine.connect() as conn:
            found = conn.execute(
                sa.text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": _pg_name(sa_url)},
            ).first()
            return found is not None
    finally:
        engine.dispose()


def create_database(url: str) -> None:
    """Create an empty database; raises :class:`FileExistsError` when it exists."""
    sa_url = make_url(url)
    if database_exists(url):
        raise FileExistsError(f"database {sa_url.database} already exists")
    if sa_url.get_backend_name() == "sqlite":
        path = sqlite_path(sa_url)
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            sqlite3.connect(path).close()
        return
    engine = _maintenance_engine(sa_url)
    try:
        with engine.connect() as conn:
            name = _quote(engine, _pg_name(sa_url))
            # the name is validated and quoted: identifiers cannot be bind parameters
            conn.execute(sa.text(f"CREATE DATABASE {name} ENCODING 'UTF8' TEMPLATE template0"))
    finally:
        engine.dispose()


def drop_database(url: str) -> bool:
    """Drop the database (closing other sessions on PostgreSQL); ``False`` if it did not exist."""
    sa_url = make_url(url)
    if sa_url.get_backend_name() == "sqlite":
        path = sqlite_path(sa_url)
        if path is None or not path.exists():
            return False
        for suffix in _SQLITE_SUFFIXES:
            Path(f"{path}{suffix}").unlink(missing_ok=True)
        return True
    if not database_exists(url):
        return False
    engine = _maintenance_engine(sa_url)
    try:
        with engine.connect() as conn:
            name = _quote(engine, _pg_name(sa_url))
            for attempt in range(_DROP_ATTEMPTS):
                try:
                    conn.execute(sa.text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
                    break
                except sa_exc.ProgrammingError as exc:
                    # FORCE cannot end processes of a superuser, such as an autovacuum worker
                    # that just started on a new database: they finish quickly, so wait
                    sqlstate = getattr(exc.orig, "sqlstate", None)
                    if sqlstate != _INSUFFICIENT_PRIVILEGE or attempt == _DROP_ATTEMPTS - 1:
                        raise
                    time.sleep(0.25)
    finally:
        engine.dispose()
    return True


def copy_database(source: str, target: str) -> None:
    """Copy database ``source`` to a new database ``target`` on the same server."""
    src, dst = make_url(source), make_url(target)
    if src.get_backend_name() != dst.get_backend_name():
        raise ValueError("copy_database needs two databases of the same kind (use dump/load)")
    if not database_exists(source):
        raise FileNotFoundError(f"database {src.database} does not exist")
    if database_exists(target):
        raise FileExistsError(f"database {dst.database} already exists")
    if src.get_backend_name() == "sqlite":
        src_path, dst_path = sqlite_path(src), sqlite_path(dst)
        if src_path is None or dst_path is None:
            raise ValueError("in-memory SQLite databases cannot be copied")
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(src_path) as src_conn, sqlite3.connect(dst_path) as dst_conn:
            src_conn.backup(dst_conn)  # a consistent copy, WAL included
        src_conn.close()
        dst_conn.close()
        return
    if (src.host, src.port) != (dst.host, dst.port):
        raise ValueError("copy_database needs both databases on one server (use dump/load)")
    engine = _maintenance_engine(src)
    try:
        with engine.connect() as conn:
            conn.execute(
                sa.text(
                    f"CREATE DATABASE {_quote(engine, _pg_name(dst))} "
                    f"TEMPLATE {_quote(engine, _pg_name(src))}"
                )
            )
    finally:
        engine.dispose()
