# SPDX-License-Identifier: Apache-2.0
"""P2.4: environments and the recordset API."""

import pytest

from modora.orm import Environment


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
