# SPDX-License-Identifier: Apache-2.0
"""P2.5: transaction cache, batch prefetch, buffered writes, flush and invalidation."""

import pytest
import sqlalchemy as sa

from modora.tests import QueryCountError, assert_query_count


@pytest.fixture
def many(env):
    countries = env["contact.country"].create(
        [{"name": f"Country {i}", "code": f"C{i}"} for i in range(5)]
    )
    customers = env["contact.contact"].create(
        [{"name": f"Customer {i}", "country_id": countries[i % 5].id} for i in range(20)]
    )
    orders = env["shop.order"].create(
        [{"name": f"SO{i:03d}", "customer_id": customers[i % 20].id} for i in range(100)]
    )
    env.invalidate_all()
    return env["shop.order"].browse(orders.ids)


def test_mapped_through_many2one_is_one_query_per_level(env, many):
    orders = env["shop.order"].search_fetch([("id", "in", many.ids)], ["customer_id"])
    with assert_query_count(env, 1):  # done-when of PLAN P2.5
        names = orders.mapped("customer_id.name")
    assert len(names) == 20


def test_search_then_mapped(env, many):
    with assert_query_count(env, 3):  # search, orders, customers
        env["shop.order"].search([("id", "in", many.ids)]).mapped("customer_id.name")
    with assert_query_count(env, 0):  # everything cached now
        env["shop.order"].browse(many.ids).mapped("customer_id.name")


def test_loop_prefetches_the_whole_set(env, many):
    with assert_query_count(env, 3):
        codes = {order.customer_id.country_id.code for order in many}
    assert codes == {f"C{i}" for i in range(5)}


def test_prefetch_reads_all_columns_at_once(env, many):
    order = many[0]
    with assert_query_count(env, 1):
        _ = (order.name, order.state, order.date, order.note, order.priority)


def test_one2many_prefetch(env, data):
    env.invalidate_all()
    orders = env["shop.order"].browse(data["orders"].ids)
    with assert_query_count(env, 1):  # the lines of all orders, with their columns
        products = [line.product for order in orders for line in order.line_ids]
    assert len(products) == 10


def test_one2many_of_many_records_reads_ids_only(env, data, monkeypatch):
    import modora.orm.models as models_module

    monkeypatch.setattr(models_module, "ONE2MANY_PREFETCH_PARENTS", 1)  # these orders are "many"
    env.invalidate_all()
    orders = env["shop.order"].browse(data["orders"].ids)
    assert len(orders) > 1
    with assert_query_count(env, 2):  # line ids of all orders, then the columns of all lines
        products = [line.product for order in orders for line in order.line_ids]
    assert len(products) == 10


def test_writes_are_buffered_and_batched(env, many):
    many.mapped("name")
    with assert_query_count(env, 0):
        many.write({"note": "hello"})
        for order in many[:10]:
            order.priority = 5
    assert env.transaction.dirty
    with assert_query_count(env, 2, exact=False):  # one UPDATE per distinct set of columns
        env.flush_all()
    assert not env.transaction.dirty
    table = env["shop.order"]._sa_table
    notes = env.cr.execute(sa.select(table.c.note).where(table.c.id.in_(many.ids))).scalars().all()
    assert set(notes) == {"hello"}


def test_search_flushes_pending_writes(env, many):
    many[:3].write({"note": "flagged"})
    assert env["shop.order"].search_count([("note", "=", "flagged")]) == 3


def test_invalidate(env, many):
    order = many[0]
    assert order.name
    table = env["shop.order"]._sa_table
    env.cr.execute(sa.update(table).where(table.c.id == order.id).values(name="Changed in SQL"))
    assert order.name != "Changed in SQL"  # still cached
    order.invalidate_recordset(["name"])
    assert order.name == "Changed in SQL"
    env.cr.execute(sa.update(table).where(table.c.id == order.id).values(name="Again"))
    env["shop.order"].invalidate_model()
    assert order.name == "Again"


def test_assert_query_count_fails_on_extra_queries(env, many):
    with (
        pytest.raises(QueryCountError, match="expected 0 queries, ran 1"),
        assert_query_count(env, 0),
    ):
        many[0].name  # noqa: B018


def test_rollback_resets_the_cache(env, data):
    alice = data["alice"]
    alice.name = "Changed"
    assert env.transaction.cache and env.transaction.dirty
    env.cr.rollback()
    assert not env.transaction.cache and not env.transaction.dirty
    assert not alice.exists()  # created in the rolled back transaction


def test_savepoint_rollback_resets_the_cache(env, data):
    alice = data["alice"]
    with pytest.raises(RuntimeError), env.cr.savepoint():
        alice.name = "Inside"
        assert alice.name == "Inside"
        raise RuntimeError
    assert alice.name == "Alice"


def test_read_fetches_only_what_the_cache_lacks(env, many):
    env.invalidate_all()
    with assert_query_count(env, 1):  # search_fetch loads the rows; read() reuses them
        rows = env["shop.order"].search_read([], ["name", "state", "priority", "customer_id"])
    assert len(rows) == len(many)
    with assert_query_count(env, 0):
        env["shop.order"].browse([row["id"] for row in rows]).read(["name", "state"])
    with assert_query_count(env, 1):  # one more column: one query for it
        env["shop.order"].browse([row["id"] for row in rows]).read(["name", "note"])
