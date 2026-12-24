# SPDX-License-Identifier: Apache-2.0
"""Database handle and transactional cursor over SQLAlchemy Core connections."""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any, Protocol, Self

import sqlalchemy as sa
from sqlalchemy import Connection, Engine, Result, create_engine, event, make_url
from sqlalchemy import exc as sa_exc
from sqlalchemy.pool import StaticPool
from sqlalchemy.sql.base import Executable

from modora.db import errors
from modora.tools import json as fast_json

__all__ = ["Callbacks", "Cursor", "Database", "TransactionHooks"]

IMMEDIATE_KEY = "modora_immediate"
PING_AFTER = 30.0
"""Seconds a pooled PostgreSQL connection may sit unused before it is checked on checkout."""
_LAST_USED = "modora_last_used"
_SCHEMA_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def _json_dumps(value: Any) -> str:
    return fast_json.dumps(value, non_str_keys=True).decode()


class Database:
    """A database reachable through one SQLAlchemy engine (and its connection pool).

    ``url`` is ``sqlite:///path.db``, ``sqlite://`` (in memory) or ``postgresql://…``. For
    PostgreSQL, ``schema`` sets the ``search_path`` of every connection (used by the tests to
    isolate runs in one database).
    """

    def __init__(
        self, url: str, *, schema: str | None = None, echo: bool = False, pool_size: int = 5
    ) -> None:
        sa_url = make_url(url)
        backend = sa_url.get_backend_name()
        kwargs: dict[str, Any] = {
            "echo": echo,
            "json_serializer": _json_dumps,
            "json_deserializer": fast_json.loads,
        }
        if backend == "postgresql":
            sa_url = sa_url.set(drivername="postgresql+psycopg")
            kwargs.update(isolation_level="REPEATABLE READ", pool_size=pool_size)
            if schema is not None:
                if not _SCHEMA_NAME.match(schema):
                    raise ValueError(f"invalid schema name: {schema!r}")
                kwargs["connect_args"] = {"options": f"-csearch_path={schema}"}
        elif backend == "sqlite":
            if schema is not None:
                raise ValueError("schema is only supported on PostgreSQL")
            if sa_url.database in (None, "", ":memory:"):
                kwargs.update(poolclass=StaticPool, connect_args={"check_same_thread": False})
        else:
            raise ValueError(f"unsupported database: {backend} (use postgresql or sqlite)")

        self.url = sa_url
        self.schema = schema
        self.engine: Engine = create_engine(sa_url, **kwargs)
        self.dialect: str = self.engine.dialect.name
        if self.dialect == "sqlite":
            _setup_sqlite(self.engine)
        else:
            _setup_postgresql(self.engine)

    @property
    def name(self) -> str:
        """Database name (file stem for SQLite)."""
        database = self.url.database or ":memory:"
        if self.dialect == "sqlite":
            return database.replace("\\", "/").rsplit("/", 1)[-1].removesuffix(".db")
        return database

    def cursor(self, *, immediate: bool = False) -> Cursor:
        """Open a cursor; it starts a transaction right away.

        ``immediate=True`` takes SQLite's write lock when each transaction begins
        (``BEGIN IMMEDIATE``), so a transaction that reads and then writes waits for other
        writers instead of failing; it changes nothing on PostgreSQL. Use it for short
        transactions that will write, such as jobs.
        """
        return Cursor(self, immediate=immediate)

    def dispose(self) -> None:
        """Close all pooled connections."""
        self.engine.dispose()

    def __repr__(self) -> str:
        return f"Database({self.url.render_as_string(hide_password=True)!r})"


def _setup_postgresql(engine: Engine) -> None:
    # Check a pooled connection on checkout only when it sat unused for a while (the server may
    # have closed it meanwhile): pinging every checkout costs a round trip per request. A
    # connection lost while in steady use fails one statement, and SQLAlchemy then replaces the
    # pool's connections (the HTTP server runs a request again when its first statement hits it).
    @event.listens_for(engine, "connect")
    def _on_connect(_dbapi_connection: Any, record: Any) -> None:
        record.info[_LAST_USED] = time.monotonic()

    @event.listens_for(engine, "checkin")
    def _on_checkin(_dbapi_connection: Any, record: Any) -> None:
        record.info[_LAST_USED] = time.monotonic()

    @event.listens_for(engine, "checkout")
    def _on_checkout(dbapi_connection: Any, record: Any, _proxy: Any) -> None:
        if time.monotonic() - record.info.get(_LAST_USED, 0.0) < PING_AFTER:
            return
        try:
            engine.dialect.do_ping(dbapi_connection)
        except Exception as exc:  # closed by the server: the pool connects again
            raise sa_exc.DisconnectionError() from exc


def _setup_sqlite(engine: Engine) -> None:
    # The stdlib driver's implicit transactions break SAVEPOINT handling; take control of
    # BEGIN ourselves, and enable foreign keys, WAL and a busy timeout on every connection.
    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_connection: Any, _record: Any) -> None:
        dbapi_connection.isolation_level = None
        cur = dbapi_connection.cursor()
        cur.execute("PRAGMA foreign_keys = ON")
        cur.execute("PRAGMA busy_timeout = 10000")
        cur.execute("PRAGMA journal_mode = WAL")
        cur.execute("PRAGMA synchronous = NORMAL")
        cur.close()

    @event.listens_for(engine, "begin")
    def _on_begin(connection: Connection) -> None:
        immediate = connection.info.get(IMMEDIATE_KEY)
        connection.exec_driver_sql("BEGIN IMMEDIATE" if immediate else "BEGIN")


class Callbacks:
    """An ordered set of callables run once, then cleared (pre/post-commit hooks).

    Adding the same callable twice keeps one entry. ``data`` is scratch space that callbacks
    can use to aggregate work until they run.
    """

    __slots__ = ("_funcs", "data")

    def __init__(self) -> None:
        self._funcs: dict[Callable[[], Any], None] = {}
        self.data: dict[str, Any] = {}

    def add(self, func: Callable[[], Any]) -> None:
        self._funcs[func] = None

    def run(self) -> None:
        # Callbacks may add more callbacks; run until none are left.
        while self._funcs:
            func = next(iter(self._funcs))
            del self._funcs[func]
            func()
        self.data.clear()

    def clear(self) -> None:
        self._funcs.clear()
        self.data.clear()

    def __len__(self) -> int:
        return len(self._funcs)


class TransactionHooks(Protocol):
    """What the ORM attaches to a cursor to keep its caches coherent."""

    def flush(self) -> None: ...

    def reset(self) -> None: ...


class Cursor:
    """One connection with an open transaction.

    ``execute`` accepts SQLAlchemy Core statements or :func:`modora.tools.sql` text clauses,
    never plain strings. ``commit`` and ``rollback`` end the transaction and start a new one, so
    the cursor stays usable until :meth:`close`. Used as a context manager, the cursor commits
    on success, rolls back on error and closes.
    """

    def __init__(self, database: Database, *, immediate: bool = False) -> None:
        self.database = database
        self.dialect: str = database.dialect
        self.query_count = 0
        self.changes = 0
        """Grows with every statement that may change data and with every commit: what was read
        while it stayed the same still holds."""
        self.client: str | None = None
        """The web client page the transaction serves, if any (``X-Modora-Client``)."""
        self._conn: Connection = database.engine.connect()
        if immediate:
            self._conn.info[IMMEDIATE_KEY] = True
        # count real round trips (a batched insert sends one statement per page of rows)
        event.listen(self._conn, "before_cursor_execute", self._count_statement)
        self._conn.begin()
        self._result: Result[Any] | None = None
        self.precommit = Callbacks()
        self.postcommit = Callbacks()
        self.prerollback = Callbacks()
        self.postrollback = Callbacks()
        self.transaction: TransactionHooks | None = None
        self.registry: Any = None  # the ORM registry that opened this cursor, if any
        # sys_registry_signal rows read in this transaction (modora.modules.read_signals):
        # the HTTP server reads them once per request; None once the transaction ends
        self.signals: dict[int, int] | None = None
        self.closed = False

    # ------------------------------------------------------------ statements
    def execute(
        self,
        statement: Executable,
        params: Mapping[str, Any] | Sequence[Mapping[str, Any]] | None = None,
    ) -> Result[Any]:
        """Execute a statement and return its result.

        ``params`` is a mapping, or a list of mappings to execute the statement for many rows.
        """
        if isinstance(statement, str):
            raise TypeError("Cursor.execute() takes a statement, not a string; use sql()")
        self._check_open()
        try:
            if params is None:
                result = self._conn.execute(statement)
            else:
                result = self._conn.execute(statement, params)  # type: ignore[arg-type]
        except sa_exc.DBAPIError as exc:
            raise errors.translate(exc) from exc
        self._result = result
        return result

    def fetch_column(
        self, statement: Executable, params: Mapping[str, Any] | None = None
    ) -> list[Any]:
        """The first column of every row of ``statement``, read straight from the driver
        (no result rows are built: much faster for long lists of ids)."""
        result = self.execute(statement, params)
        try:
            rows = result.cursor.fetchall()  # type: ignore[attr-defined]
        finally:
            result.close()
        return [row[0] for row in rows]

    def take_turns(self, name: str, key: int = 0) -> None:
        """Wait until no other transaction holds the turn ``(name, key)`` and keep it until
        this one ends: two transactions that must not overlap do not fail on each other, as
        they would by writing the same row. SQLite has one writer at a time anyway."""
        if self._conn.dialect.name == "postgresql":
            self.execute(sa.select(sa.func.pg_advisory_xact_lock(sa.func.hashtext(name), key)))

    def _count_statement(self, _conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        if not statement.startswith("BEGIN"):  # transaction control is not a query
            self.query_count += 1
            if not statement.startswith("SELECT"):
                self.changes += 1

    def _last(self) -> Result[Any]:
        if self._result is None:
            raise RuntimeError("no statement executed yet")
        return self._result

    def fetchone(self) -> Any:
        return self._last().fetchone()

    def fetchmany(self, size: int) -> list[Any]:
        return list(self._last().fetchmany(size))

    def fetchall(self) -> list[Any]:
        return list(self._last().fetchall())

    def dictfetchall(self) -> list[dict[str, Any]]:
        return [dict(row) for row in self._last().mappings()]

    @property
    def rowcount(self) -> int:
        return self._last().rowcount  # type: ignore[attr-defined]

    @property
    def connection(self) -> Connection:
        """The underlying SQLAlchemy connection (for DDL helpers and the inspector)."""
        return self._conn

    # ------------------------------------------------------------ transactions
    @contextmanager
    def savepoint(self, *, flush: bool = True) -> Iterator[None]:
        """Run a block in a savepoint; an exception rolls back only the block.

        The ORM's pending writes are flushed first (unless ``flush=False``), and its caches are
        reset when the savepoint rolls back.
        """
        self._check_open()
        if flush and self.transaction is not None:
            self.transaction.flush()
        nested = self._conn.begin_nested()
        try:
            yield
            if flush and self.transaction is not None:
                self.transaction.flush()
        except BaseException:
            nested.rollback()
            if self.transaction is not None:
                self.transaction.reset()
            raise
        else:
            nested.commit()

    def commit(self) -> None:
        """Flush the ORM, run pre-commit hooks, commit, run post-commit hooks."""
        self._check_open()
        if self.transaction is not None:
            self.transaction.flush()
        self.precommit.run()
        self.prerollback.clear()
        self.postrollback.clear()
        self.signals = None
        self.changes += 1  # what others committed meanwhile is visible from now on
        try:
            self._conn.commit()
        except sa_exc.DBAPIError as exc:
            self._restart()
            raise errors.translate(exc) from exc
        self._conn.begin()
        self.postcommit.run()

    def rollback(self) -> None:
        """Roll back, reset the ORM caches and run the rollback hooks."""
        self._check_open()
        self.precommit.clear()
        self.postcommit.clear()
        self.prerollback.run()
        self._restart()
        self.postrollback.run()

    def _restart(self) -> None:
        self.signals = None
        self._conn.rollback()
        if self.transaction is not None:
            self.transaction.reset()
        self._conn.begin()

    def run_without_transaction(self, func: Callable[[Any], Any]) -> Any:
        """Commit, then call ``func(dbapi_connection)`` outside any transaction.

        For operations a transaction forbids (SQLite ``PRAGMA foreign_keys``). ``func``
        manages its own transaction on the raw driver connection.
        """
        self.commit()
        self._conn.rollback()
        try:
            return func(self._conn.connection.dbapi_connection)
        finally:
            self._conn.begin()

    def close(self) -> None:
        """Roll back anything uncommitted and return the connection to the pool."""
        if self.closed:
            return
        try:
            self._conn.rollback()
        finally:
            self._conn.info.pop(IMMEDIATE_KEY, None)
            self._conn.close()
            self.closed = True
            self._result = None

    def _check_open(self) -> None:
        if self.closed:
            raise RuntimeError("cursor is closed")

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: type[BaseException] | None, *_: object) -> None:
        try:
            if exc_type is None and not self.closed:
                self.commit()
        finally:
            self.close()

    def __repr__(self) -> str:
        state = "closed" if self.closed else "open"
        return f"<Cursor {self.database.name} {state}>"
