# SPDX-License-Identifier: Apache-2.0
"""Sales, installed once without demo data, with a customer, products and salespeople."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from modora.orm import Command, Environment


@pytest.fixture(scope="session")
def sales_registry(install_modules):
    with install_modules("sales", with_demo=False) as registry:
        yield registry


@pytest.fixture
def env(sales_registry):
    cr = sales_registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.close()


@pytest.fixture
def shop(env):
    """What the tests sell, and to whom."""
    vat = env["catalog.tax"].create({"name": "VAT 15%", "rate": 15})
    taxes = [Command.set([vat.id])]

    def product(name: str, price: float, cost: float, **values):
        return env["catalog.product"].create(
            {"name": name, "price": price, "cost": cost, "sale_tax_ids": taxes, **values}
        )

    return SimpleNamespace(
        vat=vat,
        desk=product("Desk", 400, 250, description="Height 70 to 120 cm."),
        lamp=product("Lamp", 40, 15),
        setup=product("Setup", 80, 0, kind="service"),
        alice=env["contact.contact"].create({"name": "Alice", "email": "alice@example.com"}),
        bob=env["contact.contact"].create({"name": "Bob", "email": "bob@example.com"}),
    )


@pytest.fixture
def quote(env, shop):
    """Makes a quotation: ``quote((product, quantity), …, contact_id=…)``."""

    def make(*lines, **values):
        given = [
            line if isinstance(line, dict) else {"product_id": line[0].id, "quantity": line[1]}
            for line in lines or [(shop.desk, 2), (shop.lamp, 2)]
        ]
        return env["sales.order"].create([{
            "contact_id": shop.alice.id, "line_ids": [
                Command.create({"sequence": 10 * i, **line}) for i, line in enumerate(given, 1)
            ], **values,
        }])  # fmt: skip

    return make


@pytest.fixture
def people(env):
    """Salespeople: ``anna`` sees her own orders, ``ben`` leads the team she is in, ``carla``
    sees all and ``dora`` manages."""

    def user(login: str, group: str):
        return env["auth.user"].create({
            "name": login.title(), "login": login, "email": f"{login}@example.com",
            "group_ids": [Command.set([env.ref(f"sales.group_{group}").id])],
        })  # fmt: skip

    anna, ben = user("anna", "own"), user("ben", "team")
    carla, dora = user("carla", "all"), user("dora", "manager")
    team = env["org.team"].create({
        "name": "North", "leader_id": ben.id, "member_ids": [Command.create({"user_id": anna.id})],
    })  # fmt: skip
    return SimpleNamespace(anna=anna, ben=ben, carla=carla, dora=dora, team=team)
