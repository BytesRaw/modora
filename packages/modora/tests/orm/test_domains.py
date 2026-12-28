# SPDX-License-Identifier: Apache-2.0
"""P2.7: domains (parse, normalize, compile), ordering, search*, read_group."""

from datetime import date

import pytest

from modora import Command
from modora.orm.domains import (
    FALSE,
    TRUE,
    And,
    Cond,
    Not,
    Or,
    and_domains,
    normalize,
    or_domains,
    parse,
)
from modora.tests import assert_query_count


# ---------------------------------------------------------------- parsing (no database)
def test_parse_prefix_notation():
    a, b, c = ("x", "=", 1), ("y", "=", 2), ("z", "=", 3)
    assert parse([]) == TRUE
    assert parse([a]) == Cond("x", "=", 1)
    assert parse([a, b]) == And((Cond("x", "=", 1), Cond("y", "=", 2)))
    assert parse(["|", a, b]) == Or((Cond("x", "=", 1), Cond("y", "=", 2)))
    assert parse(["!", a]) == Not(Cond("x", "=", 1))
    tree = parse(["|", a, "&", b, c])
    assert tree == Or((Cond("x", "=", 1), And((Cond("y", "=", 2), Cond("z", "=", 3)))))
    assert parse([("x", "IN", [1, 2])]) == Cond("x", "in", (1, 2))


@pytest.mark.parametrize(
    "bad", [["&", ("x", "=", 1)], ["!"], [("x", "~~", 1)], [("x", "=")], "x = 1", [42]]
)
def test_parse_errors(bad):
    with pytest.raises(ValueError, match="domain"):
        parse(bad)


def test_normalize():
    a, b = Cond("x", "=", 1), Cond("y", "in", (1,))
    assert normalize(Not(And((a, b)))) == Or((Cond("x", "!=", 1), Cond("y", "not in", (1,))))
    assert normalize(Not(Not(a))) == a
    assert normalize(And((a, And((b, TRUE))))) == And((a, b))
    assert normalize(Or((a, TRUE))) == TRUE
    assert normalize(And((a, FALSE))) == FALSE
    assert normalize(Not(Cond("x", "<", 3))) == Not(Cond("x", "<", 3))


def test_what_another_part_makes_pointless_is_left_out():
    a, b, c = (Cond(name, "=", 1) for name in "abc")
    assert normalize(Or((And((a, b)), And((b, a, c)), a))) == a
    assert normalize(And((Or((b, a)), a))) == a
    assert normalize(Or((And((a, b)), And((b, a))))) == And((a, b))  # once
    assert normalize(Or((And((a, b)), And((a, c))))) == Or((And((a, b)), And((a, c))))
    assert normalize(Or((And((a, Or((b, c)))), And((a, b))))) == Or(
        (And((a, Or((b, c)))), And((a, b)))
    )


def test_combine_domains():
    assert and_domains([("x", "=", 1)], [("y", "=", 2), ("z", "=", 3)]) == [
        "&", "&", ("x", "=", 1), ("y", "=", 2), ("z", "=", 3),
    ]  # fmt: skip
    assert or_domains([("x", "=", 1)], []) == []
    assert or_domains([("x", "=", 1)], [("y", "=", 2)]) == ["|", ("x", "=", 1), ("y", "=", 2)]


# ---------------------------------------------------------------- search on the database
def names(records):
    return sorted(records.mapped("name"))


def test_comparison_operators(env, data):
    orders = env["shop.order"]
    assert names(orders.search([("name", "=", "SO1")])) == ["SO1"]
    assert len(orders.search([("name", "!=", "SO1")])) == 4
    assert names(orders.search([("name", "in", ["SO1", "SO2"])])) == ["SO1", "SO2"]
    assert len(orders.search([("name", "not in", ["SO1", "SO2"])])) == 3
    assert names(orders.search([("amount_total", ">", 20)])) == ["SO5"]
    assert len(orders.search([("amount_total", ">=", 12.5)])) == 5
    assert names(orders.search([("amount_total", "<", 15)])) == ["SO1"]
    assert names(orders.search([("date", "<", "2026-02-01")])) == ["SO3"]
    assert names(orders.search([("date", ">=", date(2026, 3, 1))])) == ["SO2", "SO5"]
    assert len(orders.search([("id", "in", data["orders"][:2].ids)])) == 2
    assert orders.search([("id", "=", data["orders"][0].id)]) == data["orders"][0]
    assert not orders.search([("name", "in", [])])
    assert len(orders.search([("name", "not in", [])])) == 5


def test_null_semantics(env, data):
    orders = data["orders"]
    orders[0].note = "has a note"
    model = env["shop.order"]
    assert model.search([("note", "=", False)]) == orders - orders[0]
    assert model.search([("note", "!=", None)]) == orders[0]
    # != keeps NULL values, like "is not equal to"
    assert len(model.search([("note", "!=", "has a note")])) == 4
    assert len(model.search([("note", "not in", ["has a note"])])) == 4
    assert model.search([("note", "in", ["has a note", False])]) == orders
    assert len(model.search(["!", ("note", "=", "has a note")])) == 4


def test_like_operators(env, data):
    contacts = env["contact.contact"]
    assert names(contacts.search([("name", "like", "li")])) == ["Alice"]
    assert names(contacts.search([("name", "ilike", "AL")])) == ["Alice"]
    assert names(contacts.search([("name", "not ilike", "al")])) == ["Bob"]
    assert names(contacts.search([("name", "=like", "B%")])) == ["Bob"]
    assert names(contacts.search([("name", "=ilike", "b%")])) == ["Bob"]
    env["contact.contact"].create({"name": "100%_sure"})
    assert names(contacts.search([("name", "like", "%_")])) == ["100%_sure"]  # wildcards escaped


def test_boolean_and_active(env, data):
    contacts = env["contact.contact"]
    assert names(contacts.search([])) == ["Alice", "Bob"]  # Carol is archived
    assert names(contacts.with_context(active_test=False).search([])) == ["Alice", "Bob", "Carol"]
    assert names(contacts.search([("active", "=", False)])) == ["Carol"]
    assert names(contacts.search([("is_company", "=", False)])) == ["Alice", "Bob"]
    assert not contacts.search([("is_company", "=", True)])


def test_logic(env, data):
    orders = env["shop.order"]
    found = orders.search(
        ["|", ("name", "=", "SO1"), "&", ("amount_total", ">", 20), ("state", "=", "draft")]
    )
    assert names(found) == ["SO1", "SO5"]
    assert len(orders.search(["!", "|", ("name", "=", "SO1"), ("name", "=", "SO2")])) == 3
    assert not orders.search([("name", "=", "SO1"), ("name", "=", "SO2")])


def test_many2one_paths(env, data):
    orders = env["shop.order"]
    sa_orders = orders.search([("customer_id.country_id.code", "=", "SA")])
    assert sa_orders == data["orders"].filtered(lambda o: o.customer_id == data["alice"])
    assert orders.search([("customer_id", "=", data["alice"].id)]) == sa_orders
    assert orders.search([("customer_id", "=", data["alice"])]) == sa_orders
    assert orders.search([("customer_id", "in", data["alice"])]) == sa_orders
    assert orders.search([("customer_id", "ilike", "ali")]) == sa_orders  # by name
    assert orders.search([("customer_id", "not ilike", "ali")]) == data["orders"] - sa_orders
    assert orders.search([("customer_id", "any", [("name", "=", "Alice")])]) == sa_orders
    assert (
        orders.search([("customer_id", "not any", [("name", "=", "Alice")])])
        == data["orders"] - sa_orders
    )
    assert (
        orders.search([("customer_country_code", "=", "FR")]) == data["orders"] - sa_orders
    )  # related


def test_x2many_paths(env, data):
    orders = env["shop.order"]
    data["orders"][0].line_ids[0].product = "Special"
    assert orders.search([("line_ids.product", "=", "Special")]) == data["orders"][0]
    assert orders.search([("line_ids", "any", [("product", "=", "Special")])]) == data["orders"][0]
    assert len(orders.search([("line_ids", "not any", [("product", "=", "Special")])])) == 4
    empty = orders.create({"customer_id": data["alice"].id, "name": "Empty"})
    assert orders.search([("line_ids", "=", False)]) == empty
    assert len(orders.search([("line_ids", "!=", False)])) == 5
    contacts = env["contact.contact"]
    vip, new = data["vip"], data["new"]
    assert names(contacts.search([("tag_ids", "in", [new.id])])) == ["Bob"]
    assert names(contacts.search([("tag_ids.name", "=", "VIP")])) == ["Alice", "Bob"]
    assert names(contacts.search([("tag_ids", "not in", [new.id])])) == ["Alice"]
    assert names(contacts.search([("tag_ids", "=", vip)])) == ["Alice", "Bob"]
    assert names(contacts.search([("tag_ids", "ilike", "ne")])) == ["Bob"]
    assert names(contacts.search([("order_ids.amount_total", ">", 20)])) == ["Alice"]


def test_hierarchy(env, data):
    contacts = env["contact.contact"]
    root = contacts.create({"name": "Root", "child_ids": [Command.create({"name": "Child"})]})
    child = root.child_ids
    grandchild = contacts.create({"name": "Grandchild", "parent_id": child.id})
    assert contacts.search([("id", "child_of", root.id)]) == root | child | grandchild
    assert contacts.search([("id", "parent_of", grandchild.id)]) == root | child | grandchild
    assert contacts.search([("parent_id", "child_of", root.id)]) == child | grandchild
    assert contacts.search([("id", "child_of", child.ids)]) == child | grandchild


def test_invalid_searches(env):
    orders = env["shop.order"]
    with pytest.raises(ValueError, match="invalid field"):
        orders.search([("nope", "=", 1)])
    with pytest.raises(ValueError, match="not stored"):
        env["contact.contact"].search([("order_count", "=", 1)])
    with pytest.raises(ValueError, match="invalid order"):
        orders.search([], order="name; DROP TABLE shop_order")
    with pytest.raises(ValueError, match="invalid field"):
        orders.search([], order="nope desc")


def test_ordering(env, data):
    orders = env["shop.order"]
    assert orders.search([], order="name").mapped("name") == ["SO1", "SO2", "SO3", "SO4", "SO5"]
    assert orders.search([], order="name desc").mapped("name")[0] == "SO5"
    default = orders.search([])  # _order = "date desc, id desc"
    dates = default.mapped("date")
    assert dates == sorted(dates, reverse=True)
    by_customer = orders.search([], order="customer_id, name")  # Many2one: by the comodel order
    assert [o.customer_id.name for o in by_customer] == ["Alice"] * 3 + ["Bob"] * 2
    by_country = orders.search([], order="customer_id.country_id.code desc, name")
    assert [o.customer_country_code for o in by_country][:3] == ["SA", "SA", "SA"]
    assert orders.search([], order="note desc, name").mapped("name") == [
        "SO1",
        "SO2",
        "SO3",
        "SO4",
        "SO5",
    ]
    page = orders.search([], order="name", offset=1, limit=2)
    assert page.mapped("name") == ["SO2", "SO3"]


def test_search_count_read_fetch(env, data):
    orders = env["shop.order"]
    assert orders.search_count([]) == 5
    assert orders.search_count([("amount_total", ">", 15)]) == 3
    assert orders.search_count([], limit=2) == 2
    rows = orders.search_read([("name", "=", "SO1")], ["name", "customer_id", "line_ids"])
    assert rows == [
        {
            "id": data["orders"][0].id,
            "name": "SO1",
            "customer_id": data["alice"].id,
            "line_ids": data["orders"][0].line_ids.ids,
        }
    ]


def test_read_group(env, data):
    orders = env["shop.order"]
    groups = orders.read_group([], ["customer_id"], ["__count", "amount_total:sum"])
    by_customer = {g["customer_id"]: g for g in groups}
    alice, bob = data["alice"].id, data["bob"].id
    assert by_customer[alice]["__count"] == 3
    assert by_customer[bob]["__count"] == 2
    assert by_customer[alice]["amount_total:sum"] == pytest.approx(12.5 + 17.5 + 22.5)
    months = orders.read_group([], ["date:month"], ["__count"])
    assert months == [
        {"date:month": date(2026, 1, 1), "__count": 1},
        {"date:month": date(2026, 2, 1), "__count": 2},
        {"date:month": date(2026, 3, 1), "__count": 2},
    ]
    for granularity, expected in [
        ("day", date(2026, 1, 13)),
        ("week", date(2026, 1, 12)),
        ("quarter", date(2026, 1, 1)),
        ("year", date(2026, 1, 1)),
    ]:
        first = orders.read_group([], [f"date:{granularity}"], ["__count"])[0]
        assert first[f"date:{granularity}"] == expected
    two_keys = orders.read_group(
        [("amount_total", ">", 13)],
        ["customer_id", "state"],
        ["amount_total:max", "id:count"],
        order="amount_total:max desc",
    )
    assert two_keys[0]["amount_total:max"] == pytest.approx(22.5)
    assert {g["state"] for g in two_keys} == {"draft"}
    total = orders.read_group(
        [], [], ["amount_total:sum", "amount_total:avg", "customer_id:count_distinct"]
    )
    assert total[0]["amount_total:sum"] == pytest.approx(87.5)
    assert isinstance(total[0]["amount_total:avg"], float)  # on both databases
    assert total[0]["customer_id:count_distinct"] == 2
    with pytest.raises(ValueError, match="cannot group"):
        orders.read_group([], ["line_ids"])
    with pytest.raises(ValueError, match="invalid aggregate"):
        orders.read_group([], ["state"], ["amount_total:median"])


def test_aggregate_of_periods(env, data):
    """P13.5: one number of a dashboard, and that of the period before, in one query."""
    orders = env["shop.order"]
    total = {"aggregate": "amount_total:sum"}
    everything = sum(order.amount_total for order in data["orders"])
    assert orders.aggregate_spec(**total)["value"] == everything
    assert orders.aggregate_spec() == {"value": 5}
    month = {"date": "date", "period": ["2026-02-01", "2026-03-01"]}
    february = data["orders"].filtered(lambda o: o.date.month == 2)
    january = data["orders"].filtered(lambda o: o.date.month == 1)
    env.flush_all()
    with assert_query_count(env, 1):
        found = orders.aggregate_spec(
            "amount_total:sum", [], **month, previous=["2026-01-01", "2026-02-01"]
        )
    assert found == {
        "value": sum(order.amount_total for order in february),
        "previous": sum(order.amount_total for order in january),
    }
    # the domain holds for both; nothing found is no value, and a count of nothing is 0
    one = [("id", "=", january[:1].id)]
    counted = orders.aggregate_spec("__count", one, **month, previous=["2026-01-01", "2026-02-01"])
    assert counted == {"value": 0, "previous": 1}
    assert orders.aggregate_spec("amount_total:avg", one, **month) == {"value": None}
    with pytest.raises(ValueError, match="needs a period"):
        orders.aggregate_spec(date="date")
    with pytest.raises(ValueError, match="pair of dates"):
        orders.aggregate_spec(date="date", period=["2026-01-01"])
    with pytest.raises(ValueError, match="not a stored date field"):
        orders.aggregate_spec(date="name", period=month["period"])


def test_empty_json(env):
    """Empty JSON is NULL, whichever way it was written; `{}`, `[]` and `False` are values."""
    contacts = env["contact.contact"]
    never, cleared, one, many, nothing, no = contacts.create(
        [
            {"name": "never"},
            {"name": "cleared", "data": {"a": 1}},
            {"name": "one", "data": {"a": 1}},
            {"name": "many", "data": [1, 2]},
            {"name": "nothing", "data": {}},
            {"name": "no", "data": False},
        ]
    )
    env.flush_all()
    cleared.data = None  # one row
    env.flush_all()
    every = [("id", "in", (never | cleared | one | many | nothing | no).ids)]

    def found(*condition):
        env.invalidate_all()
        return set(contacts.search([*every, condition]).mapped("name"))

    full = {"one", "many", "nothing", "no"}
    for empty in (None, False):
        assert found("data", "=", empty) == {"never", "cleared"}
        assert found("data", "!=", empty) == full
        assert found("data", "in", [empty]) == {"never", "cleared"}
        assert found("data", "not in", [empty]) == full
    assert found("data", "=", {"a": 1}) == {"one"}
    assert found("data", "!=", {"a": 1}) == {"never", "cleared", "many", "nothing", "no"}
    assert (never.data, cleared.data, nothing.data, no.data) == (None, None, {}, False)

    one.data = None  # many rows in one statement, a value among them
    many.data = None
    nothing.data = [3]
    env.flush_all()
    assert found("data", "=", None) == {"never", "cleared", "one", "many"}
    assert nothing.data == [3]
    # the lists the database writes as JSON say the same
    rows = contacts.search_read([*every, ("data", "=", None)], ["data"])
    assert [row["data"] for row in rows] == [None] * 4


RIYADH = "Asia/Riyadh"


def _orders(env, **moments):
    customer = env["contact.contact"].create({"name": "Night owl"}).id
    return env["shop.order"].create(
        [{"name": k, "date": v, "customer_id": customer} for k, v in moments.items()]
    )


def _periods(orders, spec):
    """Each group's start, count, and how many records its own domain finds."""
    groups = orders.read_group_spec([], [spec], ["__count"])["groups"]
    return [(str(g[spec]), g["__count"], orders.search_count(g["__domain"])) for g in groups]


def test_periods_are_those_of_the_user(env):
    """A deal closed at 01:00 on 1 January in Riyadh counts in January there, though it is still
    December in UTC; what opens from a group is what it counted."""
    before, midnight = "2025-12-31 20:59:59", "2025-12-31 21:00:00"  # in Riyadh
    _orders(env, before=before, at=midnight, after="2025-12-31 22:00:00", none=False)
    utc = env["shop.order"]
    here = utc.with_context(tz=RIYADH)
    none = ("None", 1, 1)
    assert _periods(utc, "date:month") == [("2025-12-01", 3, 3), none]
    assert _periods(here, "date:month") == [("2025-12-01", 1, 1), ("2026-01-01", 2, 2), none]
    assert _periods(here, "date:day") == [("2025-12-31", 1, 1), ("2026-01-01", 2, 2), none]
    assert _periods(here, "date:quarter") == [("2025-10-01", 1, 1), ("2026-01-01", 2, 2), none]
    assert _periods(here, "date:year") == [("2025-01-01", 1, 1), ("2026-01-01", 2, 2), none]
    assert _periods(here, "date:week") == [("2025-12-29", 3, 3), none]
    # a zone west of UTC, and one that does not exist (UTC)
    assert _periods(utc.with_context(tz="America/New_York"), "date:day") == [
        ("2025-12-31", 3, 3), none]  # fmt: skip
    assert _periods(utc.with_context(tz="No/Where'; --"), "date:month") == [
        ("2025-12-01", 3, 3), none]  # fmt: skip


def test_periods_follow_the_change_of_clocks(env):
    """New York is 5 hours behind UTC until 8 March 2026 at 07:00 UTC, then 4."""
    orders = env["shop.order"].with_context(tz="America/New_York")
    _orders(env, a="2026-03-08 04:59:59", b="2026-03-08 05:00:00",
            c="2026-03-09 03:59:59", d="2026-03-09 04:00:00")  # fmt: skip
    assert _periods(orders, "date:day") == [
        ("2026-03-07", 1, 1), ("2026-03-08", 2, 2), ("2026-03-09", 1, 1)]  # fmt: skip


def test_a_day_begins_where_the_user_is(env):
    orders = env["shop.order"].with_context(tz=RIYADH)
    order = _orders(env, new_year="2025-12-31 22:00:00")
    january = [("date", ">=", "2026-01-01"), ("date", "<", date(2026, 2, 1))]
    assert orders.search(january) == order
    assert not env["shop.order"].search(january)
    # a moment is one everywhere
    moment = [("date", ">=", "2025-12-31 22:00:00"), ("date", "<=", "2025-12-31T22:00:00")]
    assert orders.search(moment) == order and env["shop.order"].search_count(moment) == 1
    spec = {"date": "date", "period": ["2026-01-01", "2026-02-01"],
            "previous": ["2025-12-01", "2026-01-01"]}  # fmt: skip
    assert orders.aggregate_spec(**spec) == {"value": 1, "previous": 0}
    assert env["shop.order"].aggregate_spec(**spec) == {"value": 0, "previous": 1}
