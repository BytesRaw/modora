# SPDX-License-Identifier: Apache-2.0
"""The CRM and sales with their connection, installed once without demo data."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from modora.orm import Command, Environment


@pytest.fixture(scope="session")
def crm_sales_registry(install_modules):
    with install_modules("crm_sales", with_demo=False) as registry:
        yield registry


@pytest.fixture
def env(crm_sales_registry):
    cr = crm_sales_registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.close()


@pytest.fixture
def shelves(env):
    """A deal of 1,000, its customer and what is ordered."""
    customer = env["contact.contact"].create({"name": "Cedar", "is_company": True})
    return SimpleNamespace(
        customer=customer,
        product=env["catalog.product"].create({"name": "Shelf", "price": 10}),
        deal=env["crm.deal"].create(
            {"name": "Shelves", "organization_id": customer.id, "amount": 1000}
        ),
    )


@pytest.fixture
def order(env, shelves):
    """An order of two shelves for the deal: ``order(price, …)``."""

    def make(price: float, **values):
        line = {"product_id": shelves.product.id, "quantity": 2, "price": price, "tax_ids": []}
        return env["sales.order"].create({
            "contact_id": shelves.customer.id, "deal_id": shelves.deal.id,
            "line_ids": [Command.create(line)], **values,
        })  # fmt: skip

    return make


@pytest.fixture
def colleague(env):
    """Makes a user of some groups: ``colleague("sales.group_own")``."""

    def make(*groups: str):
        return env["auth.user"].create({
            "name": "Dina", "login": "dina", "email": "dina@example.com",
            "group_ids": [Command.set([env.ref(group).id for group in groups])],
        })  # fmt: skip

    return make
