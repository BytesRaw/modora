# SPDX-License-Identifier: Apache-2.0
"""P5.7: DB-built JSON for list reads gives exactly what search_read gives."""

from datetime import date, datetime

import pytest

from modora import fields, models
from modora.orm.json_read import float_mode, search_read_json
from modora.tests import assert_query_count
from modora.tools import json as fast_json


class Owner(models.Model):
    _name = "fast.owner"
    _order = "name, id"

    name = fields.Char()


class Item(models.Model):
    _name = "fast.item"
    _order = "sequence, id"

    name = fields.Char(required=True)
    sequence = fields.Integer()
    note = fields.Text()
    kind = fields.Selection([("a", "A"), ("b", "B")])
    price = fields.Float()
    amount = fields.Float(digits=(16, 2))
    paid = fields.Boolean()
    day = fields.Date()
    moment = fields.Datetime()
    data = fields.Json()
    owner_id = fields.Many2one("fast.owner", ondelete="set null")
    tag_ids = fields.Many2many("fast.owner", relation="fast_item_tag_rel")
    blob = fields.Binary()
    label = fields.Char(compute="_compute_label")
    doubled = fields.Float(compute="_compute_doubled", store=True)
    secret = fields.Char(groups="base.group_admin")

    def _compute_label(self) -> None:
        for item in self:
            item.label = f"#{item.name}"

    def _compute_doubled(self) -> None:
        for item in self:
            item.doubled = (item.price or 0) * 2


class OverridingItem(models.Model):
    _inherit = "fast.item"

    def search_read(self, *args, **kwargs):  # type: ignore[override]
        return super().search_read(*args, **kwargs)


FIELDS = ["name", "sequence", "note", "kind", "price", "amount", "paid", "day", "moment",
          "data", "owner_id", "doubled"]  # fmt: skip


@pytest.fixture
def items(make_registry):
    registry = make_registry(Owner, Item)
    with registry.environment() as env:
        ann, bob = env["fast.owner"].create([{"name": "Ann"}, {"name": "Bob ✓"}])
        env["fast.item"].create(
            [
                {"name": "full", "sequence": 3, "note": 'multi\nline "quoted" ✓', "kind": "a",
                 "price": 1 / 3, "amount": 7.5, "paid": True, "day": date(2026, 2, 28),
                 "moment": datetime(2026, 11, 28, 10, 30, 5), "data": {"k": [1, 2.5, None, "x"]},
                 "owner_id": bob.id},
                {"name": "empty", "sequence": 1},
                {"name": "micro", "sequence": 2, "moment": datetime(2026, 1, 2, 3, 4, 5, 120000),
                 "price": 1e-7, "amount": 0.1, "paid": False, "data": "text", "owner_id": ann.id},
                {"name": "big", "sequence": 4, "price": 1e300, "amount": 1e12, "data": [],
                 "kind": "b"},
                {"name": "infinite", "sequence": 5, "price": float("inf"), "amount": -0.01},
            ]
        )  # fmt: skip
    return registry


FLOAT_FIELDS = {"price", "amount", "doubled"}


def _same(env, domain=None, fields=FIELDS, fast=None, **kwargs):
    """Compare the fast path with search_read. ``fast=True``: it must apply; by default a
    database that cannot write some float exactly ("bounded" mode) may decline."""
    model = env["fast.item"]
    expected = model.search_read(domain or [], fields, **kwargs)
    regular = fast_json.loads(fast_json.dumps(expected))
    result = search_read_json(model, domain or [], fields, **kwargs)
    if result is None and not fast:
        assert float_mode(env) == "bounded" and FLOAT_FIELDS & set(fields)
        return regular
    assert result is not None
    assert result.length == len(expected)
    assert fast_json.loads(result.data) == regular
    return regular


def test_identical_output(items):
    with items.environment() as env:
        rows = _same(env)
        assert [row["name"] for row in rows] == ["empty", "micro", "full", "big", "infinite"]
        assert rows[4]["price"] is None  # JSON has no infinity
        assert list(rows[0]) == ["id", *FIELDS]  # same key order
        empty = rows[0]
        assert (empty["price"], empty["paid"], empty["note"], empty["owner_id"]) == (
            0,
            False,
            None,
            None,
        )
        assert rows[1]["moment"] == "2026-01-02T03:04:05.120000"
        assert rows[2]["moment"] == "2026-11-28T10:30:05"
        _same(env, fields=["owner_id", "name"])  # any field order
        _same(env, [("owner_id.name", "like", "Bob")])  # joins in the domain
        _same(env, [], ["name"], order="owner_id desc, name", limit=2, offset=1)  # ordered join
        _same(env, [("name", "=", "nothing")])
        nothing = search_read_json(env["fast.item"], [("id", "<", 0)], ["name"])
        assert nothing is not None
        assert nothing.data == b"[]"


def test_one_query(items):
    with items.environment() as env:
        model = env["fast.item"]
        model.search([]).write({"note": "pending"})  # pending writes are flushed first
        with assert_query_count(env, 1):  # (pending writes are flushed before counting)
            result = search_read_json(model, [("note", "=", "pending")], ["name"])
        assert result is not None and result.length == 5


def test_not_eligible(items, make_registry):
    with items.environment() as env:
        model = env["fast.item"]
        for fields_ in (None, [], ["label"], ["tag_ids"], ["blob"], ["nope"], "name"):
            assert search_read_json(model, [], fields_) is None, fields_
        # superuser reads fields restricted to groups; other users take the regular path
        assert search_read_json(model, [], ["secret"]) is not None
        assert search_read_json(model.with_user(2), [], ["secret"]) is None
        assert search_read_json(model, [], ["name"], limit="3") is None  # type: ignore[arg-type]


def test_overridden_reads_take_the_regular_path(make_registry):
    registry = make_registry(Owner, Item, OverridingItem)
    with registry.environment() as env:
        env["fast.item"].create({"name": "x"})
        assert search_read_json(env["fast.item"], [], ["name"]) is None


def test_floats_round_trip_on_every_sqlite_version(items):
    """SQLite before 3.51 writes JSON floats with 15 digits; the probe picks printf then."""
    import sqlite3

    with items.environment() as env:
        mode = float_mode(env)
        assert mode in ("native", "printf", "bounded")
        if env.cr.dialect == "sqlite" and sqlite3.sqlite_version_info < (3, 51):
            assert mode != "native"
        model = env["fast.item"]
        model.create(
            [{"name": f"r{i}", "price": 1 / (i + 3), "sequence": 10 + i} for i in range(50)]
        )
        _same(env, [("name", "=like", "r%")], ["name", "price"], fast=True)
        # a database without an exact float rendering keeps floats on the regular path
        env.registry.cache["json_read.float_mode"] = None
        assert search_read_json(model, [], ["name", "price"]) is None
        assert search_read_json(model, [], ["name", "paid"]) is not None


@pytest.fixture
def without_long_double(db_kind):
    """SQLite as built without an extended long double (as on Windows), when the sqlite3
    module uses a shared library that allows switching it (SQLITE_TESTCTRL_USELONGDOUBLE)."""
    import ctypes
    import ctypes.util
    import sqlite3

    if db_kind != "sqlite":
        pytest.skip("SQLite only")
    name = ctypes.util.find_library("sqlite3")
    if not name:
        pytest.skip("no shared SQLite library")
    lib = ctypes.CDLL(name)
    lib.sqlite3_libversion.restype = ctypes.c_char_p
    if lib.sqlite3_libversion().decode() != sqlite3.sqlite_version:
        pytest.skip("the sqlite3 module has its own SQLite")
    use_long_double = 34
    previous = lib.sqlite3_test_control(use_long_double, -1)
    lib.sqlite3_test_control(use_long_double, 0)
    try:
        probe = sqlite3.connect(":memory:")
        text = probe.execute("select printf('%!.17g', 1e300)").fetchone()[0]
        probe.close()
        if float(text) == 1e300:
            pytest.skip("the switch does not reach the sqlite3 module's SQLite")
        yield
    finally:
        lib.sqlite3_test_control(use_long_double, previous)


def test_floats_without_long_double(without_long_double, make_registry):
    """Windows SQLite builds convert extreme magnitudes inexactly: such values make the read
    take the regular path, ordinary ones stay on the fast path."""
    registry = make_registry(Owner, Item)
    with registry.environment() as env:
        assert float_mode(env) in ("bounded", "native")
        model = env["fast.item"]
        model.create(
            [{"name": f"m{i}", "price": (i + 1) / 7 * 10.0 ** (i % 40 - 20)} for i in range(80)]
        )
        _same(env, [], ["name", "price"], fast=True)
        model.create({"name": "huge", "price": 1e300})
        if float_mode(env) == "bounded":
            assert search_read_json(model, [], ["name", "price"]) is None
            assert search_read_json(model, [("name", "!=", "huge")], ["name", "price"])
        _same(env, [], ["name", "price"])
