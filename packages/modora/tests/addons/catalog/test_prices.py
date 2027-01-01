# SPDX-License-Identifier: Apache-2.0
"""P27.4: price lists, and a price that says which rule gave it."""

from __future__ import annotations

from datetime import date

import pytest

from modora.addons.base.models.sys_merge import merge_records
from modora.addons.catalog.models.pricelist import PriceRequest
from modora.exceptions import AccessError, UserError, ValidationError
from modora.orm import Command
from modora.tests import assert_query_count


@pytest.fixture
def shop(env, shirt):
    office = env["catalog.category"].browse(
        env["catalog.category"].name_create("Office / Paper")[0]
    )
    paper = env["catalog.product"].create(
        {"name": "Paper", "price": 5, "cost": 3.33, "category_id": office.id}
    )
    return paper, shirt


def rule(pricelist, **values):
    return pricelist.env["catalog.price.rule"].create({"pricelist_id": pricelist.id, **values})


def priced(pricelist, product, quantity=1.0, unit=None, **kwargs):
    (found,) = pricelist._prices([PriceRequest(product, quantity, unit)], **kwargs)
    return found.price, found.discount, found.rule


def test_the_nearest_rule_then_the_largest_quantity(env, shop):
    paper, shirt = shop
    prices = env["catalog.pricelist"].create({"name": "Partners"})
    assert priced(prices, paper) == (5, 0, env["catalog.price.rule"])
    everything = rule(prices, method="discount", percent=5)
    office = rule(prices, category_id=paper.category_id.parent_id.id, method="discount", percent=10)
    own = rule(prices, product_id=paper.id, price=4.5, min_quantity=10)
    more = rule(prices, product_id=paper.id, price=4.2, min_quantity=100)
    assert priced(prices, paper) == (5, 10, office)
    assert priced(prices, paper, 10) == (4.5, 0, own)
    assert priced(prices, paper, 1000) == (4.2, 0, more)
    assert priced(prices, paper, 10, env.ref("catalog.unit_dozen")) == (50.4, 0, more)  # 120
    assert priced(prices, shirt.product) == (10, 5, everything)
    (variant,) = shirt.product._variants([(shirt.product, shirt.red | shirt.large)])
    of_product = rule(prices, product_id=shirt.product.id, price=9)
    assert priced(prices, variant) == (9, 0, of_product)
    of_variant = rule(prices, product_id=variant.id, price=11)
    assert priced(prices, variant) == (11, 0, of_variant)
    assert priced(prices, shirt.product) == (9, 0, of_product)


def test_periods_margins_and_rounding(env, shop):
    paper, _shirt = shop
    prices = env["catalog.pricelist"].create({"name": "Seasons"})
    sale = rule(prices, product_id=paper.id, price=4, date_from=date(2026, 11, 1),
                date_to=date(2026, 11, 30))  # fmt: skip
    margin = rule(prices, method="margin", percent=50, round_to=0.05)
    assert priced(prices, paper, day=date(2026, 11, 30)) == (4, 0, sale)
    assert priced(prices, paper, day=date(2026, 12, 1)) == (5, 0, margin)
    with pytest.raises(ValidationError, match="between 0 and 100"):
        rule(prices, method="discount", percent=120)
    with pytest.raises(ValidationError, match="ends before it begins"):
        rule(prices, date_from=date(2026, 2, 1), date_to=date(2026, 1, 1))


def test_prices_in_another_currency(env, shop):
    paper, _shirt = shop
    euro = env.ref("locale.currency_EUR")
    env["locale.currency.rate"].create({"currency_id": euro.id, "rate": 0.8, "date": "2026-01-01"})
    prices = env["catalog.pricelist"].create({"name": "Europe", "currency_id": euro.id})
    assert priced(prices, paper) == (4, 0, env["catalog.price.rule"])
    fixed = rule(prices, product_id=paper.id, price=4.4)
    assert priced(prices, paper) == (4.4, 0, fixed)
    assert priced(prices, paper, currency=env.company.currency_id)[0] == 5.5


def test_the_price_list_of_a_customer(env):
    lists = env["catalog.pricelist"].create([{"name": n} for n in ("Own", "Group", "Default")])
    own, group, default = lists
    company = env["contact.contact"].create({"name": "Group", "is_company": True})
    person = env["contact.contact"].create({"name": "Alice", "parent_id": company.id})
    of = env["catalog.pricelist"]._of
    assert not of(person)
    env.company.pricelist_id = default
    assert of(person) == default
    company.pricelist_id = group
    assert of(person) == group
    person.pricelist_id = own
    assert of(person) == own
    own.active = False
    assert of(person) == group


def test_a_thousand_lines_with_a_constant_number_of_queries(env, taxes):
    """The *Done when* of P27.4, and of a whole document with them."""
    categories = env["catalog.category"].create([{"name": f"C{i}"} for i in range(20)])
    products = env["catalog.product"].create([
        {"name": f"P{i}", "price": 1 + i / 100, "category_id": categories[i % 20].id,
         "sale_tax_ids": [Command.set(taxes.vat.ids)]} for i in range(1000)
    ])  # fmt: skip
    prices = env["catalog.pricelist"].create({"name": "Big"})
    env["catalog.price.rule"].create([
        *({"pricelist_id": prices.id, "product_id": p.id, "price": 0.5, "min_quantity": 5}
          for p in products[::3]),
        *({"pricelist_id": prices.id, "category_id": c.id, "method": "discount", "percent": 7}
          for c in categories[::2]),
    ])  # fmt: skip
    env.flush_all()
    counts = []
    for some in (products[:10], products):
        env.invalidate_all()
        before = env.cr.query_count
        with assert_query_count(env.cr, 12, exact=False):
            found = prices._prices([PriceRequest(p, 1 + i % 9) for i, p in enumerate(some)])
        counts.append(env.cr.query_count - before)
        assert len(found) == len(some)
    assert counts[0] == counts[1], counts

    counts = []
    for some in (products[:10], products):
        env.invalidate_all()
        before = env.cr.query_count
        with assert_query_count(env.cr, 60, exact=False):
            check = env["catalog.price_check"].create({
                "pricelist_id": prices.id,
                "line_ids": [Command.create({"product_id": p.id, "quantity": 1 + i % 9})
                             for i, p in enumerate(some)],
            })  # fmt: skip
            env.flush_all()
        counts.append(env.cr.query_count - before)
    assert counts[1] <= counts[0] + 2, counts
    assert check.line_ids[4].price_note == "Big: C4, 7% off"
    assert check.line_ids[6].price_rule_id.product_id == products[6]
    assert round(sum(check.line_ids.mapped("total")), 2) == check.total


# ---------------------------------------------------------------- lines
def test_typed_prices_stay(env, shop):
    paper, _shirt = shop
    prices = env["catalog.pricelist"].create({"name": "Partners"})
    rule(prices, product_id=paper.id, price=4, min_quantity=10)
    customer = env["contact.contact"].create({"name": "Bluefin", "pricelist_id": prices.id})
    check = env["catalog.price_check"].create({
        "line_ids": [Command.create({"product_id": paper.id, "quantity": 10}),
                     Command.create({"product_id": paper.id, "quantity": 10, "price": 3})],
    })  # fmt: skip
    ours, typed = check.line_ids
    assert (ours.price, typed.price) == (5, 3)
    assert (ours.price_note, typed.price_note) == ("The price of the product", "Typed by hand")
    check.write({"contact_id": customer.id, "pricelist_id": prices.id})
    assert (ours.price, typed.price) == (4, 3) and "Partners: Paper" in ours.price_note
    ours.quantity = 1
    assert ours.price == 5
    check.action_update_prices()
    assert typed.price == 4


def test_a_price_that_comes_with_a_line_is_never_replaced(env, shop, taxes):
    """A form sends whether the price was typed; one that says no still means its price."""
    paper, _shirt = shop
    paper.sale_tax_ids = taxes.vat
    check = env["catalog.price_check"].create({"line_ids": [
        Command.create({"product_id": paper.id, "price": 3, "discount": 10, "price_manual": False}),
        Command.create({"product_id": paper.id, "price": 0, "price_manual": False}),
    ]})  # fmt: skip
    given, empty = check.line_ids
    assert (given.price, given.discount, given.tax_ids) == (3, 10, taxes.vat)
    assert empty.price == paper.price  # a new line starts with 0


def test_a_line_chooses_a_variant(env, shop):
    _paper, shirt = shop
    product = shirt.product
    lines = [{"product_id": product.id, "option_ids": [Command.set((shirt.red | shirt.large).ids)]}]
    check = env["catalog.price_check"].create({"line_ids": [Command.create(v) for v in lines]})
    assert check.line_ids.product_id.name == "T-shirt (Red, L)" and check.total == 12
    with pytest.raises(UserError, match="Choose Colour, Size of T-shirt"):
        env["catalog.price_check"].create(
            {"line_ids": [Command.create({"product_id": product.id})]}
        )


def test_the_form_prices_while_it_is_edited(env, shop, taxes, people):
    paper, shirt = shop
    paper.sale_tax_ids = taxes.vat
    prices = env["catalog.pricelist"].create({"name": "Partners"})
    rule(prices, product_id=paper.id, price=4, min_quantity=10)
    customer = env["contact.contact"].create({"name": "Bluefin", "pricelist_id": prices.id})
    env.flush_all()
    Check = env["catalog.price_check"].with_user(people.reader)
    Line = env["catalog.price_check.line"].with_user(people.reader)
    parent = {"field": "check_id", "id": None,
              "values": {"contact_id": customer.id, "pricelist_id": prices.id,
                         "currency_id": env.company.currency_id.id, "date": "2026-12-30",
                         "company_id": env.company.id}}  # fmt: skip
    spec = ["product_id", "quantity", "price", "unit_id", "tax_ids", "total", "price_note"]
    value = Line.onchange({"product_id": paper.id, "quantity": 12}, ["product_id"], spec,
                          parent=parent)["value"]  # fmt: skip
    assert value["price"] == 4 and value["total"] == 55.2
    assert value["price_note"] == "Partners: Paper, from 10"
    value = Line.onchange(
        {"product_id": shirt.product.id, "quantity": 1,
         "option_ids": [Command.set((shirt.red | shirt.large).ids)]}, ["option_ids"], spec,
        parent=parent,
    )["value"]  # fmt: skip
    assert value["price"] == 12
    value = Check.onchange(
        {"line_ids": [Command.create({"product_id": paper.id, "quantity": 12, "price": 5})],
         "contact_id": customer.id}, ["contact_id"], ["pricelist_id", "line_ids", "total"],
    )["value"]  # fmt: skip
    assert (
        value["pricelist_id"]["id"] == prices.id
        if isinstance(value["pricelist_id"], dict)
        else value["pricelist_id"]
    )
    assert value["total"] == 55.2


def test_ora_quotes_a_price(env, shop, taxes, people):
    paper, _shirt = shop
    paper.write({"sale_tax_ids": [Command.set(taxes.vat.ids)], "code": "P1"})
    prices = env["catalog.pricelist"].create({"name": "Partners"})
    rule(prices, method="discount", percent=10)
    customer = env["contact.contact"].create({"name": "Bluefin", "pricelist_id": prices.id})
    env.flush_all()
    Product = env["catalog.product"].with_user(people.reader)
    (found,) = Product.find_products("paper")
    assert (found["name"], found["price"], found["reference"]) == ("Paper", 5, "P1")
    (quote,) = Product.browse(found["id"]).quote_price(2, customer.id)
    assert (quote["untaxed"], quote["taxes"], quote["total"]) == (9, 1.35, 10.35)
    assert "Partners" in quote["why"]


def test_a_margin_tells_the_cost_only_to_who_sees_costs(env, shop, people):
    paper, _shirt = shop
    prices = env["catalog.pricelist"].create({"name": "Partners"})
    margin = rule(prices, product_id=paper.id, method="margin", percent=50)
    rule(prices, method="discount", percent=5)
    env.flush_all()
    env.invalidate_all()
    assert len(prices.with_user(people.editor).rule_ids) == 2
    env.invalidate_all()
    seen = prices.with_user(people.reader)
    assert seen.rule_ids.mapped("method") == ["discount"]
    check = (
        env["catalog.price_check"]
        .with_user(people.reader)
        .create({"pricelist_id": prices.id, "line_ids": [Command.create({"product_id": paper.id})]})
    )
    assert check.line_ids.price == 5  # 3.33 and half of it: 4.995
    assert check.line_ids.price_note == margin.display_name == "Partners: Paper"
    with pytest.raises(AccessError):
        check.with_user(people.editor).action_update_prices()


def test_merged_contacts_take_their_documents_along(env, shop):
    paper, _shirt = shop
    kept, twice = env["contact.contact"].create([{"name": "Nour"}, {"name": "Nour K."}])
    twice.pricelist_id = env["catalog.pricelist"].create({"name": "Friends"})
    check = env["catalog.price_check"].create(
        {"contact_id": twice.id, "line_ids": [Command.create({"product_id": paper.id})]}
    )
    merge_records(kept, twice)
    assert check.contact_id == kept and not twice.exists()
    assert kept.pricelist_id.name == "Friends"
