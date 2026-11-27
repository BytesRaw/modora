# SPDX-License-Identifier: Apache-2.0
"""PostgreSQL versions of the database benchmarks: raw psycopg vs SQLAlchemy Core vs ORM, and
dict-built vs DB-built JSON. Called by run.py when a PostgreSQL URL is given.

The benchmark creates and drops its own table ``bench_shop_order``.
"""

from __future__ import annotations

import random

import orjson
from bench_core import COLS, N_ROWS, best, report, suite
from sqlalchemy import (
    Boolean,
    Column,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    create_engine,
    insert,
    select,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

TABLE = "bench_shop_order"


def _engine_url(url: str) -> str:
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url.removeprefix("postgresql://")
    return url


class _Base(DeclarativeBase):
    pass


class _Order(_Base):
    __tablename__ = TABLE
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    customer_id: Mapped[int]
    amount_total: Mapped[float]
    state: Mapped[str]
    active: Mapped[bool]
    company_id: Mapped[int]


def bench_pg(url: str) -> None:
    suite("pgdb")
    print("pgdb: raw psycopg vs SQLAlchemy Core vs SQLAlchemy ORM (PostgreSQL)")
    eng = create_engine(_engine_url(url))
    md = MetaData()
    tbl = Table(
        TABLE, md,
        Column("id", Integer, primary_key=True), Column("name", String), Column("customer_id", Integer),
        Column("amount_total", Float), Column("state", String), Column("active", Boolean),
        Column("company_id", Integer),
    )  # fmt: skip
    md.drop_all(eng)
    md.create_all(eng)
    rows = [
        dict(zip(COLS, (i, f"SO{i:06d}", random.randint(1, 5000), random.random() * 1000,
                        "draft", True, 1), strict=True))
        for i in range(1, N_ROWS + 1)
    ]  # fmt: skip
    try:
        with eng.begin() as c:
            c.execute(insert(tbl), rows)

        raw = eng.raw_connection()
        try:
            cur = raw.cursor()

            def raw_fetch() -> object:
                cur.execute(select(tbl).compile(eng).string)
                return cur.fetchall()

            report(f"raw psycopg fetchall {N_ROWS} x 7", best(raw_fetch))
        finally:
            raw.close()

        def core() -> object:
            with eng.connect() as c:
                return c.execute(select(tbl)).all()

        report("SQLAlchemy Core select().all()", best(core))

        def orm() -> object:
            with Session(eng) as s:
                return s.scalars(select(_Order)).all()

        report("SQLAlchemy ORM scalars(select(Model)).all()", best(orm))

        cols = ["id", "name", "customer_id", "amount_total", "state"]
        picked = [tbl.c[c] for c in cols]

        def dict_json() -> object:
            with eng.connect() as c:
                result = c.execute(select(*picked).order_by(tbl.c.id))
                return orjson.dumps([dict(zip(cols, r, strict=True)) for r in result])

        sub = select(*picked).order_by(tbl.c.id).subquery("t")
        json_query = select(text("coalesce(json_agg(t), '[]')::text")).select_from(sub)

        def pg_json() -> object:
            with eng.connect() as c:
                return c.execute(json_query).scalar()

        report(f"[{N_ROWS:>6}] fetch -> dict -> orjson", best(dict_json))
        report(f"[{N_ROWS:>6}] PostgreSQL json_agg, Python passes bytes", best(pg_json))

        batch = rows[:50_000]

        def core_insert() -> None:
            with eng.begin() as c:
                c.execute(tbl.delete())
                c.execute(insert(tbl), batch)

        def orm_insert() -> None:
            with Session(eng) as s:
                s.execute(tbl.delete())
                s.add_all([_Order(**r) for r in batch])
                s.commit()

        report("SQLAlchemy Core insert 50k", best(core_insert, 1))
        report("SQLAlchemy ORM add_all insert 50k", best(orm_insert, 1))
    finally:
        md.drop_all(eng)
        eng.dispose()
