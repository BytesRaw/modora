# SPDX-License-Identifier: Apache-2.0
"""P9.1: batched inserts return ids in row order (``unnest`` arrays on PostgreSQL)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from modora.db.functions import INSERT_PAGE, insert_returning_ids
from modora.tests import assert_query_count


def test_insert_returning_ids_keeps_row_order(database):
    metadata = sa.MetaData()
    table = sa.Table(
        "fn_rows", metadata,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("name", sa.String()), sa.Column("qty", sa.Float()),
        sa.Column("amount", sa.Numeric(16, 2, asdecimal=False)),
        sa.Column("data", sa.JSON().with_variant(JSONB(), "postgresql")),
        sa.Column("day", sa.Date()), sa.Column("moment", sa.DateTime()),
        sa.Column("flag", sa.Boolean()), sa.Column("ref", sa.Integer()),
        sa.Column("blob", sa.LargeBinary()),
    )  # fmt: skip
    with database.engine.begin() as conn:
        metadata.create_all(conn)
    count = INSERT_PAGE * 2 + 7
    rows = [
        {"name": f"row {i}", "qty": i / 4, "amount": i * 1.25, "data": ({"i": i} if i % 2 else [i, {"j": i}]) if i % 3 else None,
         "day": date(2026, 1, 1) + timedelta(days=i % 300),
         "moment": datetime(2026, 1, 1) + timedelta(seconds=i), "flag": i % 2 == 0,
         "ref": None if i % 5 == 0 else i, "blob": b"\x00\x01" if i % 7 == 0 else None}
        for i in range(count)
    ]  # fmt: skip
    with database.cursor() as cr:
        with assert_query_count(cr, 3):  # one statement per page of rows
            ids = insert_returning_ids(cr, table, rows)
        assert len(ids) == count and ids == sorted(ids)
        stored = {row.id: row for row in cr.execute(sa.select(table))}
        for row, id_ in zip(rows, ids, strict=True):
            got = stored[id_]
            assert got.name == row["name"] and got.ref == row["ref"] and got.flag == row["flag"]
            assert got.day == row["day"] and got.moment == row["moment"]
            assert got.blob == row["blob"] and got.amount == row["amount"]
        assert stored[ids[1]].data == {"i": 1}
        assert stored[ids[2]].data == [2, {"j": 2}]  # a list is one value, not an array level
        assert insert_returning_ids(cr, table, []) == []
        [single] = insert_returning_ids(cr, table, [{"name": "one"}])
        assert stored.get(single) is None and single > ids[-1]


def test_update_rows_sets_each_row(database):
    from modora.db.functions import update_rows

    metadata = sa.MetaData()
    table = sa.Table(
        "fn_updates", metadata,
        sa.Column("id", sa.Integer, primary_key=True), sa.Column("name", sa.String()),
        sa.Column("qty", sa.Float()), sa.Column("data", sa.JSON().with_variant(JSONB(), "postgresql")),
    )  # fmt: skip
    with database.engine.begin() as conn:
        metadata.create_all(conn)
    with database.cursor() as cr:
        ids = insert_returning_ids(cr, table, [{"name": f"r{i}", "qty": 0.0} for i in range(50)])
        changes = [
            {"_id": i, "name": f"new {i}", "qty": i / 2, "data": [i, {"i": i}]} for i in ids[::2]
        ]
        with assert_query_count(cr, 1):
            update_rows(cr, table, ("data", "name", "qty"), changes)
        update_rows(cr, table, ("name",), [{"_id": ids[1], "name": "single"}])
        stored = {row.id: row for row in cr.execute(sa.select(table))}
    for change in changes:
        row = stored[change["_id"]]
        assert (row.name, row.qty, row.data) == (change["name"], change["qty"], change["data"])
    assert stored[ids[1]].name == "single" and stored[ids[3]].name == "r3"
