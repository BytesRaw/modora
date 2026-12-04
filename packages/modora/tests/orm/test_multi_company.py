# SPDX-License-Identifier: Apache-2.0
"""P11.6: ``per_company`` fields and ``Many2one(same_company=True)``."""

from __future__ import annotations

import textwrap
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

import modora.addons
from modora.exceptions import ValidationError
from modora.modules.discovery import forget_addons
from modora.orm import Environment, Registry
from modora.tests import assert_query_count

ADDON = {
    "__manifest__.py": """\
        {"name": "Company test", "version": "0.1.0", "depends": ["base"]}
    """,
    "__init__.py": "from . import models\n",
    "models.py": """\
        from modora import fields, models


        class McWarehouse(models.Model):
            _name = "mc.warehouse"
            _description = "Warehouse"

            name = fields.Char(required=True)
            company_id = fields.Many2one("org.company")


        class McProduct(models.Model):
            _name = "mc.product"
            _description = "Product"
            _order = "id"

            name = fields.Char(required=True)
            company_id = fields.Many2one("org.company")
            cost = fields.Float(per_company=True)
            code = fields.Char(per_company=True)
            stock = fields.Integer(per_company=True)
            sold = fields.Boolean(per_company=True)
            since = fields.Date(per_company=True)
            kind = fields.Selection([("a", "A"), ("b", "B")], per_company=True)
            warehouse_id = fields.Many2one("mc.warehouse", same_company=True)
            route_id = fields.Many2one("mc.warehouse", per_company=True, same_company=True)
    """,
}


@pytest.fixture(scope="module")
def registry(install_modules, tmp_path_factory) -> Iterator[Registry]:
    folder: Path = tmp_path_factory.mktemp("mc_addons")
    for relative, content in ADDON.items():
        target = folder / "mc_test" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(textwrap.dedent(content), encoding="utf-8")
    path = list(modora.addons.__path__)
    try:
        with install_modules("mc_test", addons_path=[folder]) as registry:
            yield registry
    finally:
        modora.addons.__path__[:] = path  # type: ignore[index]
        forget_addons(["mc_test"])


@pytest.fixture
def env(registry: Registry) -> Iterator[Environment]:
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {}, su=True)
    finally:
        cr.close()


@pytest.fixture
def companies(env):
    main = env.ref("base.main_company")
    other = env["org.company"].create({"name": "Second"})
    return main, other


def test_per_company_values(env, companies):
    main, other = companies
    products = env["mc.product"]
    product = products.with_company(main).create(
        {"name": "Desk", "cost": 10.5, "code": "D-1", "stock": 3, "sold": True,
         "since": "2026-01-02", "kind": "a"}
    )  # fmt: skip
    elsewhere = product.with_company(other)
    assert (elsewhere.cost, elsewhere.code, elsewhere.stock, elsewhere.since) == (
        0.0, None, 0, None
    )  # fmt: skip
    assert elsewhere.sold is False
    elsewhere.write({"cost": 12.0, "code": "D-2", "since": date(2026, 3, 4), "kind": "b"})
    assert elsewhere.cost == 12.0 and elsewhere.code == "D-2" and elsewhere.kind == "b"
    assert product.with_company(main).cost == 10.5
    env.flush_all()
    env.invalidate_all()
    # one query reads every company's values; each company sees its own
    with assert_query_count(env, 1):
        here, there = product.with_company(main), product.with_company(other)
        assert (here.cost, here.code, here.since, here.kind) == (
            10.5, "D-1", date(2026, 1, 2), "a"
        )  # fmt: skip
        assert (there.cost, there.code, there.since, there.kind) == (
            12.0, "D-2", date(2026, 3, 4), "b"
        )  # fmt: skip
    # an empty value removes only that company's value
    elsewhere.write({"code": False})
    env.flush_all()
    env.invalidate_all()
    assert elsewhere.code is None and product.with_company(main).code == "D-1"
    assert elsewhere.read(["cost", "code"])[0] == {"id": product.id, "cost": 12.0, "code": None}


def test_per_company_search_order_group(env, companies):
    main, other = companies
    products = env["mc.product"]
    a, b, c = products.with_company(main).create(
        [{"name": "A", "cost": 5.0, "stock": 1}, {"name": "B", "cost": 1.0, "stock": 2},
         {"name": "C", "cost": 3.0}]
    )  # fmt: skip
    b.with_company(other).write({"cost": 50.0, "stock": 7})
    env.flush_all()
    here, there = products.with_company(main), products.with_company(other)
    assert here.search([("cost", ">", 2)]) == a | c
    assert there.search([("cost", ">", 2)]) == b
    assert there.search([("cost", "=", False)]) == a | c
    assert here.search([("stock", "in", [1, 2])]) == a | b
    assert here.search([("id", "in", (a | b | c).ids)], order="cost") == b | c | a
    assert [g["stock:sum"] for g in here.read_group([("id", "in", (a | b).ids)], [],
                                                    ["stock:sum"])] == [3]  # fmt: skip
    groups = there.read_group([("id", "in", (a | b | c).ids)], ["stock"], ["__count"])
    assert {(g["stock"], g["__count"]) for g in groups} == {(7, 1), (None, 2)}


def test_same_company(env, companies):
    main, other = companies
    warehouses = env["mc.warehouse"]
    mine = warehouses.create({"name": "Main WH", "company_id": main.id})
    theirs = warehouses.create({"name": "Other WH", "company_id": other.id})
    shared = warehouses.create({"name": "Shared WH"})
    products = env["mc.product"]
    product = products.create({"name": "Desk", "company_id": main.id, "warehouse_id": mine.id})
    with pytest.raises(ValidationError, match="belongs to Second"):
        products.create({"name": "Lamp", "company_id": main.id, "warehouse_id": theirs.id})
    with pytest.raises(ValidationError, match="belongs to My Company, not to Second"):
        product.write({"company_id": other.id})  # its warehouse stays in the main company
    product.write({"company_id": main.id})  # (a failed write is rolled back with its request)
    with pytest.raises(ValidationError, match="belongs to Second"):
        product.write({"warehouse_id": theirs.id})
    product.write({"warehouse_id": shared.id})
    product.write({"company_id": other.id})
    # a batch is checked with a fixed number of queries
    batch = products.create(
        [{"name": f"P{i}", "company_id": main.id, "warehouse_id": mine.id} for i in range(20)]
    )
    env.flush_all()
    env.invalidate_all()
    with assert_query_count(env, 2):  # the warehouses, then their companies
        batch._check_same_company()
    # per_company links check against the current company
    product.with_company(other).write({"route_id": theirs.id})
    with pytest.raises(ValidationError, match="belongs to Second"):
        product.with_company(main).write({"route_id": theirs.id})
    product.with_company(main).write({"route_id": mine.id})
    assert product.with_company(main).route_id == mine
    assert product.with_company(other).route_id == theirs
    env.flush_all()
    assert products.with_company(other).search([("route_id", "=", theirs.id)]) == product
    assert products.with_company(main).search([("route_id.name", "=", "Main WH")]) == product


def test_field_descriptions(env):
    described = env["mc.product"].fields_get(["cost", "warehouse_id", "name"])
    assert described["cost"]["per_company"] is True
    assert described["warehouse_id"]["same_company"] is True
    assert "per_company" not in described["name"]


def test_per_company_declaration_errors():
    from modora.orm import fields

    class Bad:
        _name = "mc.bad"

    cases = [
        (fields.Char(per_company=True, required=True), "per_company fields are stored"),
        (fields.Char(per_company=True, translate=True), "per_company fields are stored"),
        (fields.Integer(per_company=True, index=True), "cannot be indexed"),
        (fields.Json(per_company=True), "scalar or many2one"),
    ]
    for field, message in cases:
        with pytest.raises(TypeError, match=message):
            field.setup_base(Bad, "name")  # type: ignore[arg-type]


def _schema_models(per_company: bool) -> list[type]:
    from modora.orm import fields, models

    class Company(models.Model):
        _name = "org.company"
        _description = "Company"

        name = fields.Char()

    class Bin(models.Model):
        _name = "mcs.bin"
        _description = "Bin"

        name = fields.Char()

    class Item(models.Model):
        _name = "mcs.item"
        _description = "Item"

        quantity = fields.Integer(per_company=per_company)
        label = fields.Char(per_company=per_company)
        bin_id = fields.Many2one("mcs.bin", per_company=per_company)

    return [Company, Bin, Item]


def test_a_field_becomes_per_company(make_registry):
    plain = make_registry(*_schema_models(False))
    with plain.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        first, second = env["org.company"].create([{"name": "One"}, {"name": "Two"}])
        shelf = env["mcs.bin"].create({"name": "Shelf"})
        env["mcs.item"].create([{"quantity": 4, "label": "Bolt", "bin_id": shelf.id}, {}])
        ids = (first.id, second.id, shelf.id)
        cr.commit()
    upgraded = make_registry(*_schema_models(True))
    upgraded.sync_schema()  # idempotent
    with upgraded.cursor() as cr:
        env = Environment(cr, 1, {"allowed_company_ids": [ids[0]]}, su=True)
        bolt, empty = env["mcs.item"].search([], order="id")
        assert (bolt.quantity, bolt.label, bolt.bin_id.id) == (4, "Bolt", ids[2])
        assert (empty.quantity, empty.label, empty.bin_id.id) == (0, None, None)
        there = bolt.with_context(allowed_company_ids=[ids[1]])
        assert (there.quantity, there.label, there.bin_id.id) == (0, None, None)
        env["mcs.bin"].browse(ids[2]).unlink()  # no foreign key is left on the column
        cr.commit()
