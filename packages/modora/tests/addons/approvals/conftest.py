# SPDX-License-Identifier: Apache-2.0
"""Approvals on the quotations of Sales: who sells, who leads and who else decides."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from modora.orm import Command, Environment


@pytest.fixture(scope="session")
def approvals_registry(install_modules):
    with install_modules("sales", with_demo=False) as registry:
        yield registry


@pytest.fixture
def env(approvals_registry):
    cr = approvals_registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.close()


@pytest.fixture
def people(env):
    """``anna`` and ``ben`` sell; ``lena`` leads their team; ``max`` and ``nora`` do not sell."""

    def user(login: str, *groups: str):
        return env["auth.user"].create({
            "name": login.title(), "login": login, "email": f"{login}@example.com",
            "group_ids": [Command.set([env.ref(name).id for name in groups or ["base.group_user"]])],
        })  # fmt: skip

    found = SimpleNamespace(
        anna=user("anna", "sales.group_all"), ben=user("ben", "sales.group_all"),
        lena=user("lena", "sales.group_all"), max=user("max"), nora=user("nora"),
    )  # fmt: skip
    found.team = env["org.team"].create({
        "name": "North", "leader_id": found.lena.id,
        "member_ids": [Command.create({"user_id": u.id}) for u in (found.anna, found.ben)],
    })  # fmt: skip
    return found


@pytest.fixture
def shop(env):
    furniture = env["catalog.category"].create({"name": "Furniture"})
    desks = env["catalog.category"].create({"name": "Desks", "parent_id": furniture.id})
    product = env["catalog.product"]
    none = [Command.set([])]
    return SimpleNamespace(
        furniture=furniture,
        desk=product.create({"name": "Desk", "price": 400, "category_id": desks.id,
                             "sale_tax_ids": none}),
        pen=product.create({"name": "Pen", "price": 1, "sale_tax_ids": none}),
        customer=env["contact.contact"].create({"name": "Alice", "email": "alice@example.com"}),
    )  # fmt: skip


@pytest.fixture
def quote(env, shop, people):
    """``quote((product, quantity[, values]), …, by=user)``: a quotation as its salesperson
    writes it."""

    def make(*lines, by=None, **values):
        by = by or people.anna
        rows = [Command.create({"product_id": line[0].id, "quantity": line[1],
                                **(line[2] if len(line) > 2 else {})})
                for line in lines or [(shop.desk, 5)]]  # fmt: skip
        return env(user=by.id, su=False)["sales.order"].create({
            "contact_id": shop.customer.id, "team_id": people.team.id, "line_ids": rows, **values,
        })  # fmt: skip

    return make


@pytest.fixture
def rule(env, people):
    def make(name="Over 1,000", **values):
        given = {"name": name, "model": "sales.order", "user_ids": [Command.set([people.max.id])],
                 **values}  # fmt: skip
        return env["approval.rule"].create(given)

    return make
