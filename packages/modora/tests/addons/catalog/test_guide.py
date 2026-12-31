# SPDX-License-Identifier: Apache-2.0
"""The examples of the guide (``docs/guide/catalogue.md``): another module's document with
prices, stored, and the helpers for amounts."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import modora.addons
from modora.modules.discovery import forget_addons
from modora.orm import Command, Environment

GUIDE = Path(__file__).parents[5] / "docs/guide/catalogue.md"
BLOCK = re.compile(r"^```python\n(.*?)^```$", re.MULTILINE | re.DOTALL)

pytestmark = pytest.mark.skipif(not GUIDE.exists(), reason="needs the repository's docs folder")


@pytest.fixture
def rental(install_modules, tmp_path):
    path = list(modora.addons.__path__)
    module = tmp_path / "addons" / "rental"
    module.mkdir(parents=True)
    (module / "__init__.py").write_text(BLOCK.findall(GUIDE.read_text(encoding="utf-8"))[0])
    (module / "__manifest__.py").write_text(
        '{"name": "Rental", "version": "1.0.0", "license": "Apache-2.0", "depends": ["catalog"]}'
    )
    with install_modules("rental", addons_path=[tmp_path / "addons"]) as registry:
        yield registry
    modora.addons.__path__[:] = path  # type: ignore[index]
    forget_addons(["rental"])


def test_an_order_of_another_module_is_priced_and_taxed(rental):
    with rental.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        vat = env["catalog.tax"].create({"name": "VAT", "rate": 15})
        drill, saw = env["catalog.product"].create([
            {"name": "Drill", "price": 10.1, "sale_tax_ids": [Command.link(vat.id)]},
            {"name": "Saw", "price": 0.33, "sale_tax_ids": [Command.link(vat.id)]},
        ])  # fmt: skip
        prices = env["catalog.pricelist"].create({"name": "Builders"})
        env["catalog.price.rule"].create(
            {"pricelist_id": prices.id, "product_id": drill.id, "price": 9}
        )
        builder = env["contact.contact"].create({"name": "Builder", "pricelist_id": prices.id})
        order = env["rental.order"].create({"contact_id": builder.id, "line_ids": [
            Command.create({"product_id": drill.id, "quantity": 2}),
            Command.create({"product_id": saw.id}), Command.create({"product_id": saw.id}),
        ]})  # fmt: skip
        env.flush_all()
        env.invalidate_all()
        assert order.pricelist_id == prices and order.line_ids.mapped("price") == [9, 0.33, 0.33]
        assert (order.untaxed, order.tax_amount, order.total) == (18.66, 2.8, 21.46)
        assert order.line_ids.mapped("tax_amount") == [2.7, 0.05, 0.05]
        # stored, so that reports add them up in the database
        [group] = env["rental.order.line"].read_group([], ["order_id"], ["total:sum"])
        assert round(group["total:sum"], 2) == order.total
        order.line_ids[1:].unlink()
        assert (order.untaxed, order.tax_amount, order.total) == (18, 2.7, 20.7)


def test_the_helpers_give_what_the_guide_says():
    code = BLOCK.findall(GUIDE.read_text(encoding="utf-8"))[1]
    names: dict[str, object] = {}
    for line in code.strip().splitlines():
        call, _hash, answer = line.partition("#")
        if answer:
            assert eval(call, names) == eval(answer), line
        elif line:
            exec(line, names)
