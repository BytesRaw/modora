# SPDX-License-Identifier: Apache-2.0
"""Baseline micro-benchmarks behind the design decisions in ARCHITECTURE.md §12.

Run:  uv run --group bench python tools/bench/bench_core.py [--only db,field,json,listjson,view,pdf]
All scratch files go to a temporary directory.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sqlite3
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

# Module level: SQLAlchemy resolves `Mapped[...]` annotations against module globals.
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
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

N_ROWS = int(os.environ.get("MODORA_BENCH_ROWS", "200000"))
COLS = ["id", "name", "customer_id", "amount_total", "state", "active", "company_id"]


def best(fn: Callable[[], object], reps: int = 3) -> float:
    times = []
    for _ in range(reps):
        start = time.perf_counter()
        fn()
        times.append(time.perf_counter() - start)
    return min(times)


# Results of the current run, collected for tools/bench/run.py: (suite, label, seconds, per).
RESULTS: list[tuple[str, str, float, int | None]] = []
_SUITE = ["-"]


def suite(name: str) -> None:
    _SUITE[0] = name


def report(label: str, seconds: float, per: int | None = None) -> None:
    RESULTS.append((_SUITE[0], label, seconds, per))
    extra = f"  ({seconds / per * 1e9:6.0f} ns/item)" if per else ""
    print(f"  {label:<58} {seconds * 1000:9.2f} ms{extra}")


def make_sqlite(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(path)
    con.execute(
        "create table shop_order(id integer primary key, name text, customer_id int,"
        " amount_total real, state text, active bool, company_id int)"
    )
    rows = [
        (i, f"SO{i:06d}", random.randint(1, 5000), random.random() * 1000, "draft", True, 1)
        for i in range(1, N_ROWS + 1)
    ]
    con.executemany("insert into shop_order values (?,?,?,?,?,?,?)", rows)
    con.commit()
    return con


def bench_db(tmp: Path) -> None:
    suite("db")
    print("db: raw sqlite3 vs SQLAlchemy Core vs SQLAlchemy ORM")
    db = tmp / "bench.db"
    con = make_sqlite(db)
    report(
        f"raw sqlite3 fetchall {N_ROWS} x 7",
        best(lambda: con.execute("select * from shop_order").fetchall()),
    )
    eng = create_engine(f"sqlite:///{db.as_posix()}")
    md = MetaData()
    tbl = Table(
        "shop_order", md,
        Column("id", Integer, primary_key=True), Column("name", String), Column("customer_id", Integer),
        Column("amount_total", Float), Column("state", String), Column("active", Boolean),
        Column("company_id", Integer),
    )  # fmt: skip

    def core() -> object:
        with eng.connect() as c:
            return c.execute(select(tbl)).all()

    report("SQLAlchemy Core select().all()", best(core))

    class Base(DeclarativeBase):
        pass

    class Order(Base):
        __tablename__ = "shop_order"
        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str]
        customer_id: Mapped[int]
        amount_total: Mapped[float]
        state: Mapped[str]
        active: Mapped[bool]
        company_id: Mapped[int]

    def orm() -> object:
        with Session(eng) as s:
            return s.scalars(select(Order)).all()

    report("SQLAlchemy ORM scalars(select(Model)).all()", best(orm))
    rows = [
        dict(zip(COLS, (i, f"SO{i}", 1, 1.0, "draft", True, 1), strict=True))
        for i in range(1, 50_001)
    ]

    def core_insert() -> None:
        with eng.begin() as c:
            c.execute(tbl.delete())
            c.execute(insert(tbl), rows)

    def orm_insert() -> None:
        with Session(eng) as s:
            s.execute(tbl.delete())
            s.add_all([Order(**r) for r in rows])
            s.commit()

    report("SQLAlchemy Core insert 50k", best(core_insert, 1))
    report("SQLAlchemy ORM add_all insert 50k", best(orm_insert, 1))
    con.close()
    eng.dispose()


def bench_field() -> None:
    suite("field")
    print("field access: descriptor-based ORM path vs dicts vs bulk")
    ids = list(range(1, N_ROWS + 1))
    cache = {"amount": {i: float(i) for i in ids}, "qty": {i: i % 7 for i in ids}}

    class Env:
        __slots__ = ("cache", "memo", "su")

        def __init__(self) -> None:
            self.cache, self.su, self.memo = cache, True, {}

    class Field:
        def __init__(self, name: str) -> None:
            self.name = name

        def __get__(self, rec, owner=None):
            if rec is None:
                return self
            env = rec.env
            _ = env.su or self in env.memo  # simulated per-read access check
            if len(rec._ids) != 1:
                raise ValueError("expected singleton")
            try:
                fc = env.memo[self]
            except KeyError:
                fc = env.memo[self] = env.cache[self.name]
            return fc[rec._ids[0]]

    class Model:
        __slots__ = ("_ids", "env")
        amount = Field("amount")
        qty = Field("qty")

        def __init__(self, env, ids) -> None:
            self.env, self._ids = env, ids

        def __iter__(self):
            for i in self._ids:
                yield Model(self.env, (i,))

    recs = Model(Env(), tuple(ids))
    dicts = [{"amount": float(i), "qty": i % 7} for i in ids]
    a, q = cache["amount"], cache["qty"]
    report(
        "descriptor: for rec in recs: rec.amount * rec.qty",
        best(lambda: sum(r.amount * r.qty for r in recs), 5),
        N_ROWS,
    )
    report("plain dicts", best(lambda: sum(d["amount"] * d["qty"] for d in dicts), 5), N_ROWS)
    report(
        "bulk: sum over cache column (mapped-style)",
        best(lambda: sum(a[i] for i in ids), 5),
        N_ROWS,
    )
    try:
        import numpy as np

        arr_a = np.array([a[i] for i in ids])
        arr_q = np.array([q[i] for i in ids], dtype=float)
        report(
            "vectorised (numpy, ~ native kernel)",
            best(lambda: float((arr_a * arr_q).sum()), 5),
            N_ROWS,
        )
    except ImportError:
        print("  numpy not installed")


def bench_json() -> None:
    suite("json")
    import msgspec
    import orjson

    print("json: stdlib vs orjson vs msgspec (100k rows)")
    rows = [
        {"id": i, "name": f"SO{i:06d}", "customer_id": {"id": i % 500, "display_name": f"C {i % 500}"},
         "amount_total": i * 1.25, "state": "draft", "active": True, "date": "2026-11-27 10:00:00"}
        for i in range(100_000)
    ]  # fmt: skip
    payload = {"result": {"length": len(rows), "records": rows}}
    enc = msgspec.json.Encoder()
    report("json.dumps", best(lambda: json.dumps(payload), 5))
    report("orjson.dumps", best(lambda: orjson.dumps(payload), 5))
    report("msgspec.json.encode", best(lambda: enc.encode(payload), 5))
    raw = orjson.dumps(payload)
    report("json.loads", best(lambda: json.loads(raw), 5))
    report("orjson.loads", best(lambda: orjson.loads(raw), 5))


def bench_listjson(tmp: Path) -> None:
    suite("listjson")
    import orjson

    print("list read -> JSON: Python dicts vs DB-built JSON")
    con = make_sqlite(tmp / "listjson.db")
    cols = ["id", "name", "customer_id", "amount_total", "state"]
    select_cols = ",".join(cols)
    json_obj = ",".join(f"'{c}',{c}" for c in cols)
    for limit in (80, N_ROWS):
        reps = 20 if limit == 80 else 3
        q = f"select {select_cols} from shop_order order by id limit {limit}"
        report(
            f"[{limit:>6}] fetch -> dict -> json.dumps",
            best(
                lambda q=q: json.dumps([dict(zip(cols, r, strict=True)) for r in con.execute(q)]),
                reps,
            ),
        )
        report(
            f"[{limit:>6}] fetch -> dict -> orjson",
            best(
                lambda q=q: orjson.dumps([dict(zip(cols, r, strict=True)) for r in con.execute(q)]),
                reps,
            ),
        )
        qj = f"select json_group_array(json_object({json_obj})) from ({q})"
        report(
            f"[{limit:>6}] DB builds JSON, Python passes bytes",
            best(lambda qj=qj: con.execute(qj).fetchone(), reps),
        )
    con.close()


def bench_view() -> None:
    suite("view")
    import orjson
    from lxml import etree

    print("view: build form + 180 xpath inheritances + JSON (lxml)")

    def el(tag: str, *children, **attrs):
        node = etree.Element(tag, {k: str(v) for k, v in attrs.items()})
        for c in children:
            node.append(c)
        return node

    def build():
        fields_ = [el("field", name=f"f{i}") for i in range(40)]
        pages = [
            el(
                "page",
                el(
                    "field",
                    el("list", *[el("field", name=f"l{j}") for j in range(10)]),
                    name=f"line{p}_ids",
                ),
                name=f"p{p}",
            )
            for p in range(8)
        ]
        return el(
            "form",
            el(
                "sheet",
                el("group", el("group", *fields_[:20]), el("group", *fields_[20:])),
                el("notebook", *pages),
            ),
        )

    def to_json(node):
        return {"tag": node.tag, "attrs": dict(node.attrib), "children": [to_json(c) for c in node]}

    def run():
        arch = build()
        for k in range(60):
            arch.xpath(f"//notebook/page[@name='p{k % 8}']/field/list")[0].append(
                el("field", name=f"ext{k}")
            )
            arch.xpath(f"//field[@name='f{k % 40}']")[0].addnext(el("field", name=f"after{k}"))
            arch.xpath(f"//field[@name='f{(k + 3) % 40}']")[0].set("readonly", "1")
        return orjson.dumps(to_json(arch))

    report("per view (cache fill)", best(run, 50))


def bench_pdf(tmp: Path) -> None:
    suite("pdf")
    import typst

    print("pdf: Typst 500-row table")
    rows = "\n".join(f"[SO{i:05d}], [Customer {i % 50}], [{i * 1.25:.2f}]," for i in range(500))
    src = tmp / "report.typ"
    src.write_text(
        f'#set page(paper: "a4")\n= Orders\n#table(columns: 3, [*Order*], [*Customer*], [*Total*], {rows})\n'
    )
    out = tmp / "report.pdf"
    typst.compile(str(src), output=str(out))  # warm-up (font loading)
    report("compile -> PDF", best(lambda: typst.compile(str(src), output=str(out)), 3))


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--only", default="db,field,json,listjson,view,pdf")
    which = set(parser.parse_args().only.split(","))
    with tempfile.TemporaryDirectory(prefix="modora-bench-", ignore_cleanup_errors=True) as d:
        tmp = Path(d)
        print(f"python {sys.version.split()[0]}, sqlite {sqlite3.sqlite_version}")
        if "db" in which:
            bench_db(tmp)
        if "field" in which:
            bench_field()
        if "json" in which:
            bench_json()
        if "listjson" in which:
            bench_listjson(tmp)
        if "view" in which:
            bench_view()
        if "pdf" in which:
            bench_pdf(tmp)


if __name__ == "__main__":
    main()
