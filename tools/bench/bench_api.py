# SPDX-License-Identifier: Apache-2.0
"""List reads as the API serves them: search_read → dicts → JSON vs DB-built JSON (PLAN P5.7).

Both paths read 10k records with 8 stored fields from a cold cache and produce the bytes an
RPC ``search_read`` response carries. The output of both is checked to parse to the same
value, and the speed-up is printed.
"""

from __future__ import annotations

import os
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta

from bench_core import report, suite

from modora import fields, models
from modora.db import Database
from modora.http.responses import dumps
from modora.orm import Environment, Registry
from modora.orm.json_read import search_read_json
from modora.tools import json as fast_json
from modora.tools import sql

N = int(os.environ.get("MODORA_BENCH_API_ROWS", "10000"))
REPEAT = int(os.environ.get("MODORA_BENCH_API_REPEAT", "5"))
FIELDS = ["name", "state", "amount", "customer_id", "date", "quantity", "paid", "note"]


class Customer(models.Model):
    _name = "bench.api.customer"

    name = fields.Char(required=True)


class Order(models.Model):
    _name = "bench.api.order"
    _order = "date desc, id"

    name = fields.Char(required=True)
    state = fields.Selection([("draft", "Draft"), ("done", "Done")], default="draft")
    amount = fields.Float(digits=(16, 2))
    customer_id = fields.Many2one("bench.api.customer", ondelete="restrict")
    date = fields.Datetime()
    quantity = fields.Integer()
    paid = fields.Boolean()
    note = fields.Text()


def _best(fn: Callable[[], object]) -> tuple[float, object]:
    best, result = float("inf"), None
    for _ in range(REPEAT):
        start = time.perf_counter()
        result = fn()
        best = min(best, time.perf_counter() - start)
    return best, result


def bench_api(url: str, suite_name: str) -> None:
    suite(suite_name)
    print(f"{suite_name}: search_read of {N} records -> JSON ({url.split(':', 1)[0]})")
    schema = f"bench_{uuid.uuid4().hex[:10]}" if url.startswith("postgresql") else None
    admin = Database(url) if schema else None
    if admin is not None:
        with admin.cursor() as cr:
            cr.execute(sql(f"CREATE SCHEMA {schema}"))
    database = Database(url, schema=schema)
    try:
        registry = Registry(database, [Customer, Order])
        registry.sync_schema()
        with registry.cursor() as cr:
            env = Environment(cr, 1, {}, su=True)
            customers = env["bench.api.customer"].create([{"name": f"C{i}"} for i in range(200)])
            start = datetime(2026, 1, 1)
            env["bench.api.order"].create(
                [
                    {
                        "name": f"SO{i:05d}", "state": "done" if i % 3 else "draft",
                        "amount": i * 1.25, "customer_id": customers.ids[i % 200],
                        "date": start + timedelta(minutes=i), "quantity": i % 17,
                        "paid": bool(i % 2), "note": None if i % 4 else f"note {i}",
                    }
                    for i in range(N)
                ]
            )  # fmt: skip
            cr.commit()
            model = env["bench.api.order"]

            def dict_path() -> bytes:
                env.invalidate_all()
                return dumps(model.search_read([], FIELDS))

            def db_path() -> bytes:
                env.invalidate_all()
                result = search_read_json(model, [], FIELDS)
                assert result is not None
                return result.data

            dict_seconds, dict_bytes = _best(dict_path)
            db_seconds, db_bytes = _best(db_path)
            assert isinstance(dict_bytes, bytes)
            assert isinstance(db_bytes, bytes)
            if fast_json.loads(dict_bytes) != fast_json.loads(db_bytes):
                raise AssertionError("the DB-built JSON differs from search_read")
            report(f"search_read {N} rows: dicts + JSON encoder", dict_seconds, N)
            report(f"search_read {N} rows: DB-built JSON", db_seconds, N)
            print(f"  DB-built JSON is {dict_seconds / db_seconds:.1f}x faster (identical output)")
    finally:
        database.dispose()
        if admin is not None:
            with admin.cursor() as cr:
                cr.execute(sql(f"DROP SCHEMA {schema} CASCADE"))
            admin.dispose()
