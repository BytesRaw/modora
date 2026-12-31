# SPDX-License-Identifier: Apache-2.0
import contextlib
from collections.abc import Iterator

import psycopg
import pytest
import sqlalchemy as sa
from sqlalchemy import Column, Integer, MetaData, String, Table, insert, select

from modora.db import ConnectionHeld, Cursor, Database, check_outside, errors
from modora.exceptions import UserError
from modora.tools import sql


@pytest.fixture
def items(database: Database) -> Table:
    md = MetaData()
    table = Table(
        "item",
        md,
        Column("id", Integer, primary_key=True),
        Column("name", String, nullable=False, unique=True),
        Column("qty", Integer),
    )
    md.create_all(database.engine)
    return table


@pytest.fixture
def cr(database: Database, items: Table) -> Iterator[Cursor]:
    cursor = database.cursor()
    yield cursor
    cursor.close()


def count(database: Database) -> int:
    with database.cursor() as other:
        return other.execute(sql("SELECT count(*) FROM item")).scalar_one()


def test_execute_core_and_sql(cr: Cursor, items: Table) -> None:
    cr.execute(insert(items), [{"name": "a", "qty": 1}, {"name": "b", "qty": 2}])
    rows = cr.execute(select(items.c.name).order_by(items.c.name)).scalars().all()
    assert rows == ["a", "b"]
    cr.execute(sql("SELECT name, qty FROM item WHERE qty > :q", q=1))
    assert cr.fetchall() == [("b", 2)]
    cr.execute(sql("SELECT name FROM item WHERE name IN :names ORDER BY name", names=["a", "b"]))
    assert [r.name for r in cr.fetchall()] == ["a", "b"]
    cr.execute(sql("SELECT name, qty FROM item ORDER BY name"))
    assert cr.dictfetchall() == [{"name": "a", "qty": 1}, {"name": "b", "qty": 2}]
    cr.execute(sql("SELECT name FROM item ORDER BY name"))
    assert cr.fetchone() == ("a",)
    assert cr.fetchmany(5) == [("b",)]


def test_string_statements_are_rejected(cr: Cursor) -> None:
    with pytest.raises(TypeError, match="use sql"):
        cr.execute("SELECT 1")  # type: ignore[arg-type]


def test_query_count(cr: Cursor) -> None:
    before = cr.query_count
    cr.execute(sql("SELECT 1"))
    cr.execute(sql("SELECT 2"))
    assert cr.query_count == before + 2


def test_commit_and_rollback_visibility(database: Database, cr: Cursor) -> None:
    cr.execute(sql("INSERT INTO item (name) VALUES (:n)", n="x"))
    assert count(database) == 0  # not committed yet
    cr.commit()
    assert count(database) == 1
    cr.execute(sql("INSERT INTO item (name) VALUES (:n)", n="y"))
    cr.rollback()
    assert count(database) == 1
    # the cursor stays usable after commit/rollback
    assert cr.execute(sql("SELECT count(*) FROM item")).scalar_one() == 1


def test_context_manager(database: Database, items: Table) -> None:
    with database.cursor() as cr:
        cr.execute(sql("INSERT INTO item (name) VALUES ('ok')"))
    assert cr.closed
    assert count(database) == 1
    with pytest.raises(RuntimeError), database.cursor() as cr:
        cr.execute(sql("INSERT INTO item (name) VALUES ('lost')"))
        raise RuntimeError
    assert count(database) == 1
    with pytest.raises(RuntimeError, match="closed"):
        cr.execute(sql("SELECT 1"))


def test_savepoint(cr: Cursor) -> None:
    cr.execute(sql("INSERT INTO item (name) VALUES ('kept')"))
    with pytest.raises(errors.UniqueViolation), cr.savepoint():
        cr.execute(sql("INSERT INTO item (name) VALUES ('inner')"))
        cr.execute(sql("INSERT INTO item (name) VALUES ('kept')"))
    with cr.savepoint():
        cr.execute(sql("INSERT INTO item (name) VALUES ('second')"))
    names = cr.execute(sql("SELECT name FROM item ORDER BY name")).scalars().all()
    assert names == ["kept", "second"]


def test_hooks(cr: Cursor) -> None:
    calls: list[str] = []
    cr.precommit.add(lambda: calls.append("pre"))
    cr.postcommit.add(lambda: calls.append("post"))
    cr.postrollback.add(lambda: calls.append("never"))
    cr.commit()
    assert calls == ["pre", "post"]
    cr.prerollback.add(lambda: calls.append("pre-rb"))
    cr.postrollback.add(lambda: calls.append("post-rb"))
    cr.postcommit.add(lambda: calls.append("never"))
    cr.rollback()
    assert calls == ["pre", "post", "pre-rb", "post-rb"]
    cr.commit()
    assert calls == ["pre", "post", "pre-rb", "post-rb"]


def test_hooks_dedupe_and_chain(cr: Cursor) -> None:
    calls: list[str] = []

    def second() -> None:
        calls.append("second")

    def first() -> None:
        calls.append("first")
        cr.precommit.add(second)

    cr.precommit.add(first)
    cr.precommit.add(first)
    cr.commit()
    assert calls == ["first", "second"]


class Hooks:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def flush(self) -> None:
        self.calls.append("flush")

    def reset(self) -> None:
        self.calls.append("reset")


def test_transaction_hooks(cr: Cursor) -> None:
    hooks = Hooks()
    cr.transaction = hooks
    cr.commit()
    assert hooks.calls == ["flush"]
    cr.rollback()
    assert hooks.calls == ["flush", "reset"]
    hooks.calls.clear()
    with pytest.raises(ValueError), cr.savepoint():
        raise ValueError
    assert hooks.calls == ["flush", "reset"]


@pytest.mark.parametrize(
    ("statement", "error"),
    [
        ("INSERT INTO item (name) VALUES (NULL)", errors.NotNullViolation),
        ("INSERT INTO item (name) VALUES ('dup'), ('dup')", errors.UniqueViolation),
        ("SELECT * FROM missing_table", errors.ProgrammingError),
    ],
)
def test_error_translation(cr: Cursor, statement: str, error: type[Exception]) -> None:
    with pytest.raises(error), cr.savepoint():
        cr.execute(sql(statement))


def test_fk_and_check_violations(database: Database) -> None:
    with database.cursor() as cr:
        cr.execute(sql("CREATE TABLE parent (id INTEGER PRIMARY KEY)"))
        cr.execute(
            sql(
                "CREATE TABLE child (id INTEGER PRIMARY KEY,"
                " parent_id INTEGER REFERENCES parent(id),"
                " qty INTEGER CONSTRAINT child_qty_positive CHECK (qty > 0))"
            )
        )
    with database.cursor() as cr:
        with pytest.raises(errors.ForeignKeyViolation), cr.savepoint():
            cr.execute(sql("INSERT INTO child (id, parent_id, qty) VALUES (1, 99, 1)"))
        with pytest.raises(errors.CheckViolation) as info, cr.savepoint():
            cr.execute(sql("INSERT INTO child (id, qty) VALUES (2, 0)"))
        assert info.value.constraint == "child_qty_positive"
        assert isinstance(info.value, errors.IntegrityError)
        assert not errors.is_retryable(info.value)


def test_database_properties(database: Database) -> None:
    assert database.dialect in {"sqlite", "postgresql"}
    assert database.name
    assert "Database(" in repr(database)
    with pytest.raises(ValueError, match="unsupported"):
        Database("mysql://localhost/x")


def test_in_memory_sqlite() -> None:
    db = Database("sqlite://")
    with db.cursor() as cr:
        cr.execute(sql("CREATE TABLE t (x INTEGER)"))
        cr.execute(sql("INSERT INTO t VALUES (1)"))
    with db.cursor() as cr:
        assert cr.execute(sql("SELECT x FROM t")).scalar_one() == 1
    db.dispose()


def test_in_ids_renders_one_array_parameter_on_postgresql():
    from sqlalchemy.dialects import postgresql, sqlite

    from modora.db.functions import in_ids

    table = sa.table("t", sa.column("id"))
    stmt = sa.select(table.c.id).where(in_ids(table.c.id, [3, 1, 2]))
    pg = stmt.compile(dialect=postgresql.psycopg.dialect())
    # untyped parameter typed by the cast (no ::VARCHAR): the server hashes the array
    assert "t.id = ANY (CAST(%(param_1)s AS INTEGER[]))" in str(pg)
    assert pg.construct_params() == {"param_1": [3, 1, 2]}  # one parameter, sent as "{3,1,2}"
    process = pg.binds["param_1"].type._cached_bind_processor(pg.dialect)
    assert process is not None and process([3, 1, 2]) == "{3,1,2}"
    lite = stmt.compile(dialect=sqlite.dialect())
    assert "IN (__[POSTCOMPILE_" in str(lite)
    empty = sa.select(table.c.id).where(in_ids(table.c.id, []))
    assert "false" in str(empty.compile(dialect=postgresql.dialect())).lower()


def test_in_ids_statements_are_cached():
    """Other ids give the same cache key (the ids are parameters), so the statement is compiled
    once; an empty list renders other SQL, so it has its own key."""
    from modora.db.functions import in_ids

    table = sa.table("t", sa.column("id"))

    def key(ids: list[int]) -> object:
        found = sa.select(table.c.id).where(in_ids(table.c.id, ids))._generate_cache_key()
        assert found is not None
        return found.key

    assert key([1, 2, 3]) == key([7, 8])
    assert key([]) != key([1])


def test_in_ids_cached_statements_bind_their_own_ids(database: Database, items: Table) -> None:
    from modora.db.functions import in_ids

    with database.cursor() as cr:
        cr.execute(insert(items), [{"name": f"i{i}", "qty": i} for i in range(6)])
        ids = cr.execute(select(items.c.id).order_by(items.c.id)).scalars().all()
        for chosen in ([ids[0], ids[2]], [ids[5]], [ids[1], ids[3], ids[4]], []):
            stmt = select(items.c.id).where(in_ids(items.c.id, chosen)).order_by(items.c.id)
            assert cr.execute(stmt).scalars().all() == sorted(chosen)


def test_in_ids_is_fast_on_large_lists(database: Database, items: Table) -> None:
    """10,000 ids over 10,000 rows, before and after PostgreSQL analyzes the table: a linear
    search of the array per row took about 7 s; the hashed array takes about 10 ms."""
    import time

    from modora.db.functions import in_ids

    n = 10_000
    with database.cursor() as cr:
        cr.execute(insert(items), [{"name": f"i{i}", "qty": i} for i in range(n)])
        ids = list(cr.execute(select(items.c.id)).scalars())
        for analyzed in (False, True):
            if analyzed and database.dialect == "postgresql":
                cr.execute(sql("ANALYZE item"))
            started = time.perf_counter()
            rows = cr.execute(select(items.c.id, items.c.name).where(in_ids(items.c.id, ids)))
            assert len(rows.all()) == n
            cr.execute(sa.update(items).where(in_ids(items.c.id, ids)).values(qty=0))
            assert time.perf_counter() - started < 1.5, f"analyzed={analyzed}"
        cr.execute(sa.delete(items).where(in_ids(items.c.id, ids[: n // 2])))
        assert cr.execute(sql("SELECT count(*) FROM item")).scalar_one() == n // 2


def test_date_trunc_is_cached_per_granularity():
    from modora.db.functions import date_trunc

    table = sa.table("t", sa.column("d"))

    def key(granularity: str) -> object:
        found = sa.select(date_trunc(granularity, table.c.d))._generate_cache_key()
        assert found is not None
        return found.key

    assert key("month") == key("month")
    assert key("month") != key("year")


def _kill(admin: Database, pid: int) -> None:
    with admin.cursor() as cr:
        cr.execute(sa.text("SELECT pg_terminate_backend(:pid, 5000)"), {"pid": pid})


def _backend_pid(database: Database) -> int:
    with database.cursor() as cr:
        return cr.execute(sa.text("SELECT pg_backend_pid()")).scalar_one()


@pytest.mark.pg
def test_lost_connections_are_replaced(pg_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    import modora.db.cursor as cursor_module

    database, admin = Database(pg_url), Database(pg_url)
    try:
        # a connection in steady use is not pinged: its loss fails one statement ...
        _kill(admin, _backend_pid(database))
        with pytest.raises(errors.ConnectionLost), database.cursor() as cr:
            cr.execute(sa.text("SELECT 1"))
        assert _backend_pid(database)  # ... and the pool connects again
        # a connection unused for PING_AFTER seconds is checked on checkout and replaced
        lost = _backend_pid(database)
        _kill(admin, lost)
        monkeypatch.setattr(cursor_module, "PING_AFTER", 0.0)
        assert _backend_pid(database) != lost
    finally:
        database.dispose()
        admin.dispose()


@pytest.mark.sqlite_only
def test_write_after_others_wrote_is_retryable(database: Database, items: Table) -> None:
    """A transaction that read before another one committed cannot write (SQLite reports
    ``SQLITE_BUSY_SNAPSHOT``); run again, it can."""
    with database.cursor() as cr:
        cr.execute(select(items.c.id)).all()
        with database.cursor() as other:
            other.execute(insert(items), {"name": "a", "qty": 1})
            other.commit()
        with pytest.raises(errors.LockNotAvailable) as info:
            cr.execute(insert(items), {"name": "b", "qty": 2})
        assert errors.is_retryable(info.value)
        cr.rollback()
        cr.execute(insert(items), {"name": "b", "qty": 2})
        cr.commit()
    assert count(database) == 2


# ---------------------------------------------------------------- P20.3: other services
def test_outside_gives_the_connection_back(database: Database, items: Table) -> None:
    pool = database.engine.pool
    calls = []
    with database.cursor() as cr:
        cr.releasable, cr.on_outside = True, calls.append
        cr.execute(insert(items), [{"name": "before", "qty": 1}])
        with cr.outside():
            assert pool.checkedout() == 0  # type: ignore[attr-defined]
            check_outside("a service")  # fine here
            assert count(database) == 1  # what came before is committed
            with pytest.raises(RuntimeError, match="cannot be used inside"):
                cr.execute(sql("SELECT 1"))
            with cr.outside():  # already
                pass
        assert calls == [True, False] and cr.checkpoints == 1
        cr.execute(insert(items), [{"name": "after", "qty": 1}])
        cr.rollback()
        assert cr.checkpoint()
    assert count(database) == 1


def test_outside_keeps_a_transaction_that_is_not_released(database: Database, items: Table) -> None:
    with database.cursor() as cr:
        cr.execute(insert(items), [{"name": "a", "qty": 1}])
        with cr.outside():
            check_outside("a service")
            with pytest.raises(RuntimeError, match="cannot be used inside"):
                cr.execute(sql("SELECT 1"))
        assert not cr.checkpoint() and cr.checkpoints == 0
        cr.releasable = True
        with cr.savepoint(), cr.outside():
            pass
        assert not cr.checkpoints
        cr.rollback()
    assert count(database) == 0


def test_a_connection_held_during_an_outside_call_fails_the_test(cr: Cursor) -> None:
    """The fixtures of ``modora.tests`` make the warning an error, whatever the client."""
    from email.message import EmailMessage

    from modora.addons.base.models.auth_oidc import _fetch_json
    from modora.addons.base.models.sys_event import post
    from modora.addons.mail.models.route import _imap_read
    from modora.addons.mail.transport import _send
    from modora.ai import FakeProvider, Message, Request

    address = "http://127.0.0.1:9/"  # nothing listens there
    request = Request("fake", [Message.user("Hello")])
    for call in (
        lambda: post(address, b"", {}, 1),
        lambda: _fetch_json(address),
        lambda: _imap_read({"mail.imap_host": "127.0.0.1", "mail.imap_port": "9"}),
        lambda: _send("127.0.0.1", 9, "none", None, "", EmailMessage()),
        lambda: FakeProvider(["Hi"]).complete(request),
        lambda: FakeProvider(["Hi"]).models(),
    ):
        with pytest.raises(ConnectionHeld):
            call()
        with cr.outside(), contextlib.suppress(OSError, UserError):
            call()


def test_a_full_pool_is_reported_quickly(db_kind: str, database: Database) -> None:
    waits = []
    small = Database(database.url.render_as_string(hide_password=False), schema=database.schema,
                     pool_size=1, max_overflow=1, pool_timeout=0.1)  # fmt: skip
    small.on_wait = lambda seconds, got: waits.append((seconds >= 0.1, got))
    try:
        with small.cursor(), small.cursor(), pytest.raises(errors.PoolFull):
            small.cursor()
        assert waits == [(True, False)]
        small.cursor().close()
        assert len(waits) == 1
    finally:
        small.dispose()


def test_a_database_that_does_not_answer_is_said_so() -> None:
    from modora.http.errors import describe

    away = Database("postgresql://nobody:secret@127.0.0.1:9/away?connect_timeout=2")
    with pytest.raises(errors.Unreachable) as refused:
        away.cursor()
    info = describe(refused.value)
    assert (info.status, info.headers) == (503, {"Retry-After": "5"})
    assert "127.0.0.1" not in info.message


@pytest.mark.pg
@pytest.mark.parametrize("then", ["close", "rollback", "commit"])
def test_a_database_that_goes_away_during_a_transaction(
    pg_url: str, monkeypatch: pytest.MonkeyPatch, then: str
) -> None:
    """The connection breaks and no other can be made: the caller hears that it was lost, and
    the cursor closes without asking the database again."""
    database, admin = Database(pg_url), Database(pg_url)

    def away(*_: object, **__: object) -> None:
        raise psycopg.OperationalError("the server is away")

    cr = database.cursor()
    try:
        _kill(admin, cr.execute(sql("SELECT pg_backend_pid()")).scalar_one())
        monkeypatch.setattr(database.engine.dialect, "connect", away)
        with pytest.raises(errors.ConnectionLost) as lost:
            cr.commit() if then == "commit" else cr.execute(sql("SELECT 1"))
        assert not isinstance(lost.value, errors.Unreachable)
        if then == "rollback":
            with pytest.raises(errors.Unreachable):
                cr.rollback()
    finally:
        cr.close()
        database.dispose()
        admin.dispose()
    assert cr.closed


@pytest.mark.pg
def test_searches_of_texts_are_never_prepared(database):
    """A prepared statement gets one plan for every text, which may read the whole table."""
    if database.dialect != "postgresql":  # MODORA_TEST_PG_URL may be set in a run on SQLite
        pytest.skip("PostgreSQL only")
    with database.cursor() as cr:
        for _ in range(8):
            cr.execute(
                sql("SELECT relname FROM pg_class WHERE relname ILIKE :text"), {"text": "%x%"}
            )
            cr.execute(sql("SELECT relname FROM pg_class WHERE relname = :text"), {"text": "x"})
        prepared = cr.execute(sql("SELECT statement FROM pg_prepared_statements")).scalars().all()
        assert any("relname = " in statement for statement in prepared)
        assert not any("ILIKE" in statement for statement in prepared)
