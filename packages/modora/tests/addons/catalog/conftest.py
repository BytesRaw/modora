# SPDX-License-Identifier: Apache-2.0
"""The catalogue, installed once without demo data, with a few products, taxes and people."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from modora.orm import Command, Environment

FEATURES = ("group_variants", "group_packages", "group_pricelists")


@pytest.fixture(scope="session")
def catalog_registry(install_modules):
    with install_modules("catalog", with_demo=False) as registry:
        yield registry


@pytest.fixture
def env(catalog_registry):
    cr = catalog_registry.cursor()
    try:
        env = Environment(cr, 1, {"lang": "en_US"}, su=True)
        env.ref("base.group_user").write(
            {"implied_ids": [Command.link(env.ref(f"catalog.{name}").id) for name in FEATURES]}
        )
        env.company.country_id = env.ref("locale.country_SA")
        yield env
    finally:
        cr.close()


@pytest.fixture
def taxes(env):
    def tax(name: str, **values):
        return env["catalog.tax"].create({"name": name, **values})

    return SimpleNamespace(
        vat=tax("VAT 15%", rate=15),
        vat_in=tax("VAT 15% in the price", rate=15, included=True),
        low=tax("VAT 5%", rate=5),
        deposit=tax("Deposit", kind="fixed", amount=0.25, sequence=20),
    )


@pytest.fixture
def shirt(env):
    """A T-shirt in two colours and two sizes; an L costs 2 more."""
    options = {}
    for name, values in {"Colour": ["Red", "Blue"], "Size": ["M", "L"]}.items():
        attribute = env["catalog.attribute"].create(
            {"name": name, "value_ids": [Command.create({"name": value}) for value in values]}
        )
        options.update({value.name.lower(): value for value in attribute.value_ids})
    red, blue, m, large = (options[key] for key in ("red", "blue", "m", "l"))
    product = env["catalog.product"].create({
        "name": "T-shirt", "price": 10, "code": "TS", "attribute_ids": [
            Command.create({"attribute_id": red.attribute_id.id,
                            "value_ids": [Command.set([red.id, blue.id])]}),
            Command.create({"attribute_id": m.attribute_id.id,
                            "value_ids": [Command.set([m.id, large.id])]}),
        ],
        "extra_ids": [Command.create({"value_id": large.id, "amount": 2})],
    })  # fmt: skip
    return SimpleNamespace(product=product, red=red, blue=blue, m=m, large=large)


@pytest.fixture
def people(env):
    """``reader`` is any user, ``editor`` edits products, ``manager`` prices and taxes."""

    def user(login: str, group: str):
        return env["auth.user"].create({
            "name": login.title(), "login": login, "email": f"{login}@example.com",
            "group_ids": [Command.set([env.ref(group).id])],
        })  # fmt: skip

    return SimpleNamespace(
        reader=user("reader", "base.group_user"),
        editor=user("editor", "catalog.group_products"),
        manager=user("manager", "catalog.group_manager"),
    )
