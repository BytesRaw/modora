# SPDX-License-Identifier: Apache-2.0
"""P27.3: taxes of documents and the rules that pick them."""

from __future__ import annotations

import pytest

from modora.exceptions import ValidationError
from modora.orm import Command


@pytest.fixture
def products(env, taxes):
    drinks = env["catalog.category"].browse(env["catalog.category"].name_create("Food / Drinks")[0])
    return env["catalog.product"].create([
        {"name": "Water", "price": 0.9, "category_id": drinks.id,
         "sale_tax_ids": [Command.set((taxes.low | taxes.deposit).ids)]},
        {"name": "Pen", "price": 1.15, "sale_tax_ids": [Command.set(taxes.vat_in.ids)]},
        {"name": "Setup", "price": 100, "kind": "service",
         "sale_tax_ids": [Command.set(taxes.vat.ids)]},
    ])  # fmt: skip


def check(env, contact, *lines, **values):
    return env["catalog.price_check"].create({
        "contact_id": contact.id if contact else False,
        "line_ids": [Command.create({"product_id": product.id, "quantity": quantity})
                     for product, quantity in lines], **values,
    })  # fmt: skip


def test_a_document_adds_up(env, products):
    water, pen, setup = products
    found = check(env, None, (water, 12), (pen, 3), (setup, 1.5))
    assert found.line_ids.mapped("untaxed") == [10.8, 3.0, 150.0]
    assert found.line_ids.mapped("tax_amount") == [3.54, 0.45, 22.5]
    assert found.line_ids.mapped("total") == [14.34, 3.45, 172.5]
    assert (found.untaxed, found.tax_amount, found.total) == (163.8, 26.49, 190.29)
    assert "VAT 5%: " in found.tax_summary and "Deposit: " in found.tax_summary
    found.line_ids[2].quantity = 1
    assert found.total == 132.79  # and the lines follow each other


def test_groups_hold_taxes(env, taxes, products):
    both = env["catalog.tax"].create({
        "name": "Drinks", "kind": "group",
        "child_ids": [Command.set((taxes.low | taxes.deposit).ids)],
    })  # fmt: skip
    assert both._flat() == taxes.low | taxes.deposit
    products[0].sale_tax_ids = both
    assert check(env, None, (products[0], 12)).total == 14.34
    with pytest.raises(ValidationError, match="no other group"):
        env["catalog.tax"].create(
            {"name": "All", "kind": "group", "child_ids": [Command.link(both.id)]}
        )


def test_the_first_rule_that_fits_decides(env, taxes, products):
    water, pen, setup = products
    Rule = env["catalog.tax.rule"]
    france, saudi = env.ref("locale.country_FR"), env.ref("locale.country_SA")
    drinks = water.category_id.parent_id
    _reverse, _export, vip, _food = Rule.create([
        {"name": "Reverse charge", "area": "some", "country_ids": [Command.link(france.id)],
         "customer": "business", "sequence": 1},
        {"name": "Export", "area": "abroad", "kind": "goods", "sequence": 2},
        {"name": "Diplomats", "sequence": 0},
        {"name": "Food at home", "area": "home", "category_id": drinks.id,
         "tax_ids": [Command.set(taxes.vat.ids)], "sequence": 3},
    ])  # fmt: skip
    group, business, embassy = env["contact.contact"].create([
        {"name": "Groupe", "is_company": True, "country_id": france.id, "tax_id": "FR40303265045"},
        {"name": "Consumer", "country_id": france.id},
        {"name": "Embassy", "country_id": saudi.id},
    ])  # fmt: skip
    person = env["contact.contact"].create(
        {"name": "Alice", "parent_id": group.id, "country_id": france.id}
    )
    vip.contact_id = embassy

    def rules(contact, **kwargs):
        found = Rule._choose(products, "sale", contact, **kwargs)
        return [found[p.id].rule.name or None for p in products]

    assert rules(None) == ["Food at home", None, None]
    assert rules(group) == rules(person) == ["Reverse charge"] * 3
    assert rules(business) == ["Export", "Export", None]
    assert rules(business, country=saudi) == ["Food at home", None, None]
    assert rules(embassy) == ["Diplomats"] * 3
    choice = Rule._choose(products, "sale", None)
    assert choice[water.id].taxes == taxes.vat and choice[pen.id].taxes == taxes.vat_in

    # the tax in a price is not paid by who does not pay taxes
    found = check(env, group, (pen, 1), (setup, 1))
    assert found.line_ids.mapped("price") == [1.0, 100.0] and found.total == 101
    assert found.line_ids[0].price_note.endswith("; Reverse charge")
    with pytest.raises(ValidationError, match="choose the countries"):
        Rule.create({"name": "Nowhere", "area": "some"})


def test_an_archived_rule_decides_nothing(env, taxes, products):
    rules = env["catalog.tax.rule"]
    rules.create({"name": "Export", "active": False})
    # code that looks at archived records too, as the loading of data does
    choice = rules.with_context(active_test=False)._choose(products[0], "sale")[products[0].id]
    assert not choice.rule and choice.taxes == products[0].sale_tax_ids


def test_a_tax_in_use_is_archived(env, taxes, products):
    with pytest.raises(ValidationError, match="archive the tax instead"):
        taxes.vat.unlink()
    taxes.vat.active = False
    assert not check(env, None, (products[2], 1)).tax_amount
