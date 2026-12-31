# SPDX-License-Identifier: Apache-2.0
"""Three suppliers of paper, one of them abroad, and a buyer."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from modora.orm import Command, Environment


@pytest.fixture(scope="session")
def purchasing_registry(install_modules):
    with install_modules("purchasing", with_demo=False) as registry:
        yield registry


@pytest.fixture
def env(purchasing_registry):
    cr = purchasing_registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.close()


@pytest.fixture
def shop(env):
    contact, product, none = env["contact.contact"], env["catalog.product"], [Command.set([])]
    euro = env["locale.currency"].with_context(active_test=False).search([("name", "=", "EUR")])
    euro.active = True
    company = env["org.company"].browse(1)
    env["locale.currency.rate"].create([
        {"currency_id": company.currency_id.id, "date": "2020-01-01", "rate": 1.0},
        {"currency_id": euro.id, "date": "2020-01-01", "rate": 0.5},  # one euro is two dollars
    ])  # fmt: skip
    make = lambda name, email: contact.create({"name": name, "email": f"{email}@example.com"})  # noqa: E731
    office = env["catalog.category"].create({"name": "Office"})
    return SimpleNamespace(
        euro=euro, office=office,
        north=make("North Paper", "north"), south=make("South Supplies", "south"),
        west=make("West Papier", "west"),
        paper=product.create({"name": "Paper", "cost": 4, "category_id": office.id,
                              "purchase_tax_ids": none}),
        toner=product.create({"name": "Toner", "cost": 60, "category_id": office.id,
                              "purchase_tax_ids": none}),
    )  # fmt: skip


@pytest.fixture
def buyer(env):
    return env["auth.user"].create({
        "name": "Bea", "login": "bea", "email": "bea@example.com",
        "group_ids": [Command.set([env.ref("purchasing.group_own").id])],
    })  # fmt: skip


@pytest.fixture
def own(env, buyer):
    """The environment of the buyer."""
    return env(user=buyer.id, su=False)


@pytest.fixture
def asked(own, shop):
    """Paper and toner, asked of three suppliers."""
    request = own["purchasing.request"].create({
        "subject": "Autumn",
        "supplier_ids": [Command.set([shop.north.id, shop.south.id, shop.west.id])],
        "line_ids": [Command.create({"product_id": shop.paper.id, "quantity": 100}),
                     Command.create({"product_id": shop.toner.id, "quantity": 2})],
    })  # fmt: skip
    request.action_make()
    return request


@pytest.fixture
def answer(asked, shop):
    """``answer(supplier, (price, days), …)``: what a buyer types in for a supplier, line by
    line; ``None``: they do not have it."""

    def give(supplier, *offers, **values):
        order = asked.order_ids.filtered(lambda one: one.contact_id == supplier)
        for line, offer in zip(order.line_ids, offers, strict=True):
            line.write({"no_offer": True} if offer is None
                       else {"price": offer[0], "days": offer[1]})  # fmt: skip
        if values:
            order.write(values)
        return order

    return give
