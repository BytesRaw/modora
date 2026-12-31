# SPDX-License-Identifier: Apache-2.0
"""The catalogue as somebody sees it who tries it: demo data, settings, and the form without
what its reader may not see."""

from __future__ import annotations

import pytest

from modora.orm import Command, Environment


@pytest.fixture(scope="module")
def registry(install_modules):
    with install_modules("catalog", with_demo=True) as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.close()


def tabs(env: Environment) -> list[str]:
    found: list[str] = []

    def walk(node):
        if node["tag"] == "page":
            found.append(node["attrs"].get("string"))
        for child in node["children"]:
            walk(child)

    walk(env["catalog.product"].get_views([[None, "form"]])["views"]["form"]["arch"])
    return found


def test_the_demo_shop_has_prices_for_its_customer(env):
    bluefin = env.ref("contact.company_bluefin")
    check = env["catalog.price_check"].create({"contact_id": bluefin.id, "line_ids": [
        Command.create({"product_id": env.ref(f"catalog.product_{key}").id, "quantity": quantity})
        for key, quantity in [("paper", 60), ("pen", 10), ("desk", 1), ("water", 24)]
    ]})  # fmt: skip
    assert check.line_ids.mapped("price") == [4.2, 1.2, 364, 0.9]
    assert check.line_ids.mapped("discount") == [0, 10, 0, 0]
    assert (
        check.untaxed == 648.4 and check.total == 749.5
    )  # 94.02 of VAT, 1.08 of the reduced one, 6 of deposits
    shirt = env.ref("catalog.product_shirt")
    assert shirt.variant_count == 3 and env.ref("catalog.product_shirt_black_xl").price == 16


def test_a_form_leaves_out_the_tabs_its_reader_may_not_see(env):
    demo = env(user=env.ref("base.user_demo").id, su=False)
    admin = env(user=env.ref("base.user_admin").id, su=False)
    assert tabs(admin) == ["Description", "Parts", "Variants", "Packages", "Suppliers", "Other"]
    assert tabs(demo) == ["Description", "Parts", "Variants", "Packages", "Other"]
    settings = (
        env["sys.settings"]
        .with_user(env.ref("base.user_admin"))
        .create({"group_variants": False, "group_packages": False})
    )
    settings.execute()
    env.flush_all()
    env.invalidate_all()
    assert tabs(demo) == ["Description", "Parts", "Other"]


def test_a_customer_brings_their_price_list_in_the_form(env):
    demo = env(user=env.ref("base.user_demo").id, su=False)
    bluefin, partners = env.ref("contact.company_bluefin"), env.ref("catalog.pricelist_partners")
    spec = ["contact_id", "pricelist_id", "currency_id", "line_ids", "total"]
    found = demo["catalog.price_check"].onchange({"contact_id": bluefin.id}, ["contact_id"], spec)
    assert found["value"]["pricelist_id"] == partners.id, found
