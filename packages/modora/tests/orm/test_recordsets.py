# SPDX-License-Identifier: Apache-2.0
"""P2.4: environments and the recordset API."""

import pytest

from modora.orm import Environment, fields, models
from modora.tests import assert_query_count


def test_environment_basics(env):
    assert env.uid == 1 and env.su
    assert env["shop.order"]._name == "shop.order"
    assert not env["shop.order"]
    assert "shop.order" in env and "nope" not in env
    assert Environment(env.cr, 1, {}, su=True) is env  # memoised per transaction
    other = env(context={"lang": "fr"})
    assert other is not env and other.lang == "fr"
    assert other.transaction is env.transaction  # one cache per transaction
    with pytest.raises(KeyError, match="unknown model"):
        env["nope"]
    with pytest.raises(TypeError):
        env.context["x"] = 1  # type: ignore[index]


def test_variants(env, data):
    alice = data["alice"]
    assert alice.sudo(False).env.su is False
    assert alice.sudo().env.su is True
    as_user = alice.with_user(7)
    assert as_user.env.uid == 7 and not as_user.env.su
    ctx = alice.with_context(lang="fr", tz="UTC")
    assert ctx.env.context == {"lang": "fr", "tz": "UTC"}
    assert ctx.with_context({"only": 1}).env.context == {"only": 1}
    assert alice.with_company(3).env.context["allowed_company_ids"] == [3]
    assert ctx == alice  # same records, other env


def test_set_operations(env, data):
    alice, bob, carol = data["alice"], data["bob"], data["carol"]
    both = alice | bob
    assert len(both) == 2
    assert (both | alice) == both
    assert (both & bob) == bob
    assert (both - alice) == bob
    assert len(alice + alice) == 2
    assert alice in both and carol not in both
    assert alice.id in both
    assert both[0] == alice and both[-1] == bob
    assert both[:1] == alice
    assert list(reversed(both)) == [bob, alice]
    assert bool(both) and not env["contact.contact"]
    assert hash(alice) == hash(env["contact.contact"].browse(alice.id))
    with pytest.raises(TypeError):
        alice | data["vip"]  # type: ignore[operator]


def test_ensure_one_and_exists(env, data):
    alice = data["alice"]
    assert alice.ensure_one() is alice
    with pytest.raises(ValueError, match="single record"):
        (alice | data["bob"]).ensure_one()
    with pytest.raises(ValueError, match="single record"):
        env["contact.contact"].ensure_one()
    ghost = env["contact.contact"].browse([alice.id, 999_999])
    assert ghost.exists() == alice


def test_filtered_mapped_sorted_grouped(env, data):
    orders = data["orders"]
    big = orders.filtered(lambda o: o.amount_total > 15)
    assert all(o.amount_total > 15 for o in big) and big
    assert orders.filtered("customer_id.country_id") == orders
    assert sorted(orders.mapped("name")) == ["SO1", "SO2", "SO3", "SO4", "SO5"]
    assert orders.mapped("customer_id") == data["alice"] | data["bob"]
    assert sorted(orders.mapped("customer_id.country_id.code")) == ["FR", "SA"]  # one per country
    assert orders.mapped("customer_id") == data["bob"] | data["alice"]  # equality ignores order
    assert (data["alice"] | data["bob"])._ids != (data["bob"] | data["alice"])._ids
    assert data["alice"] <= orders.mapped("customer_id") and data["alice"] < orders.mapped(
        "customer_id"
    )
    assert orders.mapped(lambda o: o.name[-1]) == [o.name[-1] for o in orders]
    by_name = orders.sorted("name")
    assert by_name.mapped("name") == ["SO1", "SO2", "SO3", "SO4", "SO5"]
    assert orders.sorted("name", reverse=True).mapped("name")[0] == "SO5"
    assert orders.sorted(key=lambda o: -o.amount_total)[0].amount_total == max(
        orders.mapped("amount_total")
    )
    assert orders.sorted() == env["shop.order"].search([("id", "in", orders.ids)])
    groups = orders.grouped("customer_id")
    assert set(groups) == {data["alice"], data["bob"]}
    assert sum(len(g) for g in groups.values()) == 5
    assert orders.filtered_domain([("customer_id.name", "=", "Alice")]) == orders.filtered(
        lambda o: o.customer_id.name == "Alice"
    )


def test_item_access(env, data):
    alice = data["alice"]
    assert alice["name"] == "Alice"
    alice["email"] = "alice@example.com"
    assert alice.email == "alice@example.com"
    assert repr(alice) == f"contact.contact({alice.id},)"
    assert alice.display_name == "Alice"
    assert data["orders"][0].display_name.startswith("SO")
    assert env["contact.country"].browse(data["sa"].id).display_name == "Saudi Arabia"


def test_many2many_conditions_through_a_relation_are_joined(make_registry):
    """The conditions of the linked records (a field's domain, a user's access rule) and their
    order may follow a many2one: its table is joined, or another row could meet them."""

    class Team(models.Model):
        _name = "test.team"

        name = fields.Char()
        leader = fields.Char()

    class Task(models.Model):
        _name = "test.task"
        _order = "team_id, id"

        name = fields.Char()
        team_id = fields.Many2one("test.team")

    class Board(models.Model):
        _name = "test.board"

        task_ids = fields.Many2many("test.task")
        ann_task_ids = fields.Many2many(
            "test.task", relation="board_ann_rel", domain=[("team_id.leader", "=", "ann")]
        )

    registry = make_registry(Team, Task, Board)
    with registry.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        ben, ann = env["test.team"].create([{"leader": "ben"}, {"leader": "ann"}])
        tasks = env["test.task"].create([
            {"name": "last", "team_id": ann.id}, {"name": "first", "team_id": ben.id},
        ])  # fmt: skip
        board = env["test.board"].create({"task_ids": tasks.ids, "ann_task_ids": tasks.ids})
        env.flush_all()
        env.invalidate_all()
        assert board.ann_task_ids.mapped("name") == ["last"]
        assert board.task_ids.mapped("name") == ["first", "last"]


def _one_by_one(records, name):
    return [record[name] for record in records]


@pytest.mark.parametrize("name", ["name", "date", "state", "amount_total", "line_count", "note",
                                  "priority", "deadline", "customer_country_code"])  # fmt: skip
def test_mapped_reads_what_each_record_reads(env, data, name):
    """In one pass over the cache: stored, computed, related and empty values."""
    orders = data["orders"]
    env.flush_all()
    env.invalidate_all()
    values = orders.mapped(name)  # nothing cached
    assert values == orders.mapped(name)  # all of it cached
    env.invalidate_all()
    assert orders[2][name] == values[2]  # (some of it cached)
    assert orders.mapped(name) == values
    env.invalidate_all()
    assert _one_by_one(orders, name) == values
    assert [type(value) for value in values] == [type(v) for v in _one_by_one(orders, name)]


def test_mapped_of_unwritten_and_new_records(env, data):
    order, line = data["orders"][0], data["orders"][0].line_ids[0]
    line.quantity = 7  # not written yet; its subtotal is not computed yet
    assert order.line_ids.mapped("subtotal") == _one_by_one(order.line_ids, "subtotal")
    assert order.line_ids.mapped("subtotal")[0] == 17.5
    draft = env["shop.order"].new({"line_ids": [("update", line.id, {"price": 3})]}, origin=order)
    assert draft.line_ids.mapped("subtotal") == [21.0, 10.0]
    assert draft.line_ids.mapped("product") == ["Pen", "Ink"]
    assert env["shop.order"].mapped("name") == []
    assert order.line_ids.mapped("id") == order.line_ids.ids


def test_the_lines_of_a_form_come_without_who_wrote_them(env, data):
    order = data["orders"][0]
    env.flush_all()
    env.invalidate_all()
    with assert_query_count(env.cr, 1):
        assert order.line_ids.mapped("product") == ["Pen", "Ink"]
        assert order.line_ids.mapped("subtotal") == [2.5, 10.0]
    with assert_query_count(env.cr, 1):  # all lines at once, when asked for
        assert all(line.create_date and line.write_date for line in order.line_ids)
