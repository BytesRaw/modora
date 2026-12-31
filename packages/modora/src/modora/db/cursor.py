# SPDX-License-Identifier: Apache-2.0
"""Database handle and transactional cursor over SQLAlchemy Core connections."""

from __future__ import annotations

import logging
import re
import threading
import time
import warnings
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from typing import Any, Protocol, Self

import sqlalchemy as sa
from sqlalchemy import Connection, Engine, Result, create_engine, event, make_url
from sqlalchemy import exc as sa_exc
from sqlalchemy.pool import QueuePool, StaticPool
from sqlalchemy.sql.base import Executable

from modora.db import errors
from modora.db.amounts import SQLITE_FUNCTIONS
from modora.db.functions import SQLITE_LOCAL_TIME, sqlite_local_time
from modora.tools import json as fast_json

__all__ = [
    "Callbacks",
    "ConnectionHeld",
    "Cursor",
    "Database",
    "TransactionHooks",
    "check_outside",
]

IMMEDIATE_KEY = "modora_immediate"
PING_AFTER = 30.0
"""Seconds a pooled PostgreSQL connection may sit unused before it is checked on checkout."""
_LAST_USED = "modora_last_used"
_logger = logging.getLogger(__name__)
_SCHEMA_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


class ConnectionHeld(ResourceWarning):
    """An outside service is called while the thread holds a database connection. Everybody else
    waits for one meanwhile: call it inside :meth:`Cursor.outside`. (An error in tests, with the
    fixtures of ``modora.tests``.)"""


class _Held(threading.local):
    """The open cursors of a thread."""

    def __init__(self) -> None:
        self.cursors: list[Cursor] = []


_held = _Held()


def check_outside(service: str) -> None:
    """Warn (:class:`ConnectionHeld`) when this thread holds a database connection. Code that
    calls another service (AI providers, mail servers, webhooks) says so here first."""
    if any(not cr.closed and not cr.is_outside for cr in _held.cursors):
        warnings.warn(
            f"{service} is called while a database connection is held (use cr.outside())",
            ConnectionHeld, stacklevel=3,
        )  # fmt: skip


def _json_dumps(value: Any) -> str:
    return fast_json.dumps(value, non_str_keys=True).decode()


class Database:
    """A database reachable through one SQLAlchemy engine (and its connection pool).

    ``url`` is ``sqlite:///path.db``, ``sqlite://`` (in memory) or ``postgresql://…``. For
    PostgreSQL, ``schema`` sets the ``search_path`` of every connection (used by the tests to
    isolate runs in one database).

    The pool keeps ``pool_size`` connections open and adds up to ``max_overflow`` under load;
    who finds all of them in use waits ``pool_timeout`` seconds for one, then gets
    :class:`~modora.db.errors.PoolFull`.
    """

    def __init__(
        self,
        url: str,
        *,
        schema: str | None = None,
        echo: bool = False,
        pool_size: int = 10,
        max_overflow: int = 5,
        pool_timeout: float = 30.0,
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
            kwargs.update(isolation_level="REPEATABLE READ")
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
        if "poolclass" not in kwargs:
            kwargs.update(pool_size=pool_size, max_overflow=max_overflow, pool_timeout=pool_timeout)

        self.url = sa_url
        self.schema = schema
        self.engine: Engine = create_engine(sa_url, **kwargs)
        self.capacity = pool_size + max_overflow
        self.pool_timeout = pool_timeout
        self.zones: dict[str, bool] = {}
        """Time zones asked for, and whether the database knows them."""
        self.on_wait: Callable[[float, bool], Any] | None = None
        """Called with the seconds somebody waited for a connection of the full pool, and
        whether they got one (:mod:`modora.metrics`)."""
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

    def connect(self) -> Connection:
        """A connection of the pool; raises :class:`~modora.db.errors.PoolFull` when none
        becomes free in time and :class:`~modora.db.errors.Unreachable` when the database does
        not answer."""
        pool = self.engine.pool
        full = isinstance(pool, QueuePool) and pool.checkedout() >= self.capacity
        started = time.perf_counter() if full else 0.0
        got = False
        try:
            connection = self.engine.connect()
            got = True
            return connection
        except sa_exc.TimeoutError:
            raise errors.PoolFull(
                f"all {self.capacity} connections to {self.name} are in use"
            ) from None
        except sa_exc.OperationalError as exc:
            raise errors.Unreachable(str(exc.orig).strip(), orig=exc.orig) from None
        finally:
            if full and self.on_wait is not None:
                self.on_wait(time.perf_counter() - started, got)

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

    # A statement that ran a few times is prepared, and then has one plan for every parameter.
    # For a text to look for that plan is a guess, often reading the whole table where the
    # trigram index finds the few rows at once (100,000 products: 350 ms instead of 14): such
    # a statement is planned with its text each time, which takes a fraction of a millisecond.
    @event.listens_for(engine, "do_execute")
    def _on_execute(cursor: Any, statement: str, parameters: Any, context: Any) -> bool:
        if " ILIKE " not in statement or context is None or context._is_server_side:
            return False
        cursor.execute(statement, parameters, prepare=False)
        return True


def _setup_sqlite(engine: Engine) -> None:
    # The stdlib driver's implicit transactions break SAVEPOINT handling; take control of
    # BEGIN ourselves, and enable foreign keys, WAL and a busy timeout on every connection.
    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_connection: Any, _record: Any) -> None:
        dbapi_connection.isolation_level = None
        dbapi_connection.create_function(
            SQLITE_LOCAL_TIME, 2, sqlite_local_time, deterministic=True
        )
        for name, (arguments, function) in SQLITE_FUNCTIONS.items():
            dbapi_connection.create_function(name, arguments, function, deterministic=True)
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
        self.releasable = False
        """Whether :meth:`outside` may commit and give the connection back: set by who runs the
        transaction and lets its work be committed in parts (HTTP requests, jobs)."""
        self.on_outside: Callable[[bool], Any] | None = None
        """Called with ``True`` when the connection was given back, ``False`` before another is
        taken."""
        self.is_outside = False
        self.checkpoints = 0
        """How often :meth:`checkpoint` committed: from then on, running the work again from its
        start would do that part twice."""
        self._immediate = immediate
        self._savepoints = 0
        self._conn: Connection = self._connect()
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
        _held.cursors[:] = [cr for cr in _held.cursors if not cr.closed]
        _held.cursors.append(self)

    def _connect(self) -> Connection:
        conn = self.database.connect()
        if self._immediate:
            conn.info[IMMEDIATE_KEY] = True
        # count real round trips (a batched insert sends one statement per page of rows)
        event.listen(conn, "before_cursor_execute", self._count_statement)
        try:
            conn.begin()
        except BaseException:
            conn.close()
            raise
        return conn

    # ------------------------------------------------------------ statements
    def knows_zone(self, name: str) -> bool:
        """Whether :class:`~modora.db.functions.local_time` can use the time zone ``name``:
        PostgreSQL has a list of its own, which may be older (asked once per process)."""
        if self.dialect != "postgresql":
            return True
        known = self.database.zones.get(name)
        if known is None:
            found = sa.text("SELECT EXISTS (SELECT 1 FROM pg_timezone_names WHERE name = :name)")
            known = self.database.zones[name] = bool(self.execute(found, {"name": name}).scalar())
            if not known:
                _logger.warning(
                    "PostgreSQL does not know the time zone %s: groups are in UTC", name
                )
        return known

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
        self._savepoints += 1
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
        finally:
            self._savepoints -= 1

    def checkpoint(self) -> bool:
        """Commit what was done so far where that is allowed (:attr:`releasable`, no savepoint
        open), so that running the work again does not repeat it; returns whether it did."""
        if not self.releasable or self._savepoints:
            return False
        self.commit()
        self.checkpoints += 1
        return True

    @contextmanager
    def outside(self) -> Iterator[None]:
        """Call another service in the block, without holding a database connection.

        The transaction is committed and its connection given back; after the block a new
        transaction begins, and records are read again. Read what the call needs before the
        block and write its result after it: the database cannot be used inside. Where the
        transaction may not be committed in parts (a savepoint, a script or a test that did not
        set :attr:`releasable`) it stays open::

            with self.env.cr.outside():
                answer = service.ask(question)
            self.write({"answer": answer})
        """
        if self.is_outside:  # already
            yield
            return
        self._check_open()
        released = self.checkpoint()
        if released:
            self._conn.rollback()
            self._release()
            if self.on_outside is not None:
                self.on_outside(True)
        self.is_outside = True
        try:
            yield
        finally:
            self.is_outside = False
            if released:
                try:
                    if self.on_outside is not None:
                        self.on_outside(False)
                    # the result is written now: SQLite waits for its turn at the start
                    # instead of failing when another writer was faster
                    self._immediate = True
                    self._conn = self._connect()
                except BaseException:
                    self.closed = True  # there is no connection to close
                    raise
                if self.transaction is not None:
                    self.transaction.reset()

    def _release(self) -> None:
        if not self._conn.invalidated:  # asking a lost connection for its info connects again
            self._conn.info.pop(IMMEDIATE_KEY, None)
        self._conn.close()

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
            with suppress(errors.Unreachable):  # what broke the commit says more
                self._restart()
            raise errors.translate(exc) from exc
        self._begin()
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
        self._begin()

    def _begin(self) -> None:
        """Start the next transaction, on a new connection when this one was lost."""
        try:
            self._conn.begin()
        except sa_exc.OperationalError as exc:
            if not self._conn.invalidated:
                raise
            raise errors.Unreachable(str(exc.orig).strip(), orig=exc.orig) from None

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
            self._release()
            self.closed = True
            self._result = None
            if self in _held.cursors:
                _held.cursors.remove(self)

    def _check_open(self) -> None:
        if self.closed:
            raise RuntimeError("cursor is closed")
        if self.is_outside:
            raise RuntimeError("the database cannot be used inside cr.outside()")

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
