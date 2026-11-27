# SPDX-License-Identifier: Apache-2.0
"""P2.12: performance contracts. Batch operations on 10k records run a bounded number of
statements, whatever the number of records (no N+1). Timing baselines live in tools/bench."""

import math

import pytest

from modora import Command
from modora.orm.fields import PREFETCH_MAX
from modora.tests import assert_query_count

N = 10_000
PAGE = 1000  # rows per INSERT statement
PREFETCH = PREFETCH_MAX  # records fetched together
pytestmark = pytest.mark.bench


@pytest.fixture
def big(env):
    customers = env["contact.contact"].create([{"name": f"C{i}"} for i in range(100)])
    with assert_query_count(env, math.ceil(N / PAGE), exact=False):
        orders = env["shop.order"].create(
            [{"name": f"SO{i}", "customer_id": customers[i % 100].id} for i in range(N)]
        )
    env.invalidate_all()
    return orders


def test_cold_mapped_is_bounded(env, big):
    # search + one fetch per prefetch batch of orders + one fetch of the 100 customers
    with assert_query_count(env, 1 + math.ceil(N / PREFETCH) + 1):
        names = env["shop.order"].search([]).mapped("customer_id.name")
    assert len(names) == 100


def test_read_is_bounded(env, big):
    with assert_query_count(env, 2):  # search with names, then one read of the other columns
        rows = env["shop.order"].search_fetch([], ["name"]).read(["name", "state", "customer_id"])
    assert len(rows) == N


def test_write_and_flush_is_bounded(env, big):
    orders = env["shop.order"].search_fetch([], ["name"])
    with assert_query_count(env, 2, exact=False):  # one batched UPDATE (+ its RETURNING-free page)
        orders.write({"note": "batch"})
        env.flush_all()


def test_compute_chain_is_bounded(env, big):
    orders = env["shop.order"].search([])
    env["shop.order.line"].create([{"order_id": o.id, "product": "P", "price": 1} for o in orders])
    env.flush_all()
    lines = env["shop.order.line"].search([])
    with assert_query_count(env, 6 * (N // PAGE) + 5, exact=False):
        lines.write({"price": 2})
        env.flush_all()
    assert sum(orders.mapped("amount_total")) == 2 * N


def test_read_group_is_one_query(env, big):
    with assert_query_count(env, 1):
        groups = env["shop.order"].read_group([], ["customer_id"], ["__count"])
    assert len(groups) == 100


def test_unlink_is_bounded(env, big):
    orders = env["shop.order"].search([])
    with assert_query_count(env, 10 + N // PAGE, exact=False):
        orders.unlink()
    assert not env["shop.order"].search_count([])


def test_one2many_create_commands_are_batched(env, data):
    lines = [Command.create({"product": f"P{i}", "price": i}) for i in range(500)]
    with assert_query_count(env, 2):  # one insert for the order, one for its 500 lines
        env["shop.order"].create({"customer_id": data["alice"].id, "line_ids": lines})
