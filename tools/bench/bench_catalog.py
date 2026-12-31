# SPDX-License-Identifier: Apache-2.0
"""The catalogue at scale on PostgreSQL (PLAN P27.2, P27.4): 100,000 products, 80,000 of them
variants, imported from a file, then found by name, reference and barcode, and priced.

Each case has a target (ARCHITECTURE §5.9). A case above its target is named; one above
``LIMIT`` times it fails the suite, in CI too, as in ``bench_crm``.
``MODORA_BENCH_CATALOG_PRODUCTS`` makes a smaller run (targets still apply).
"""

from __future__ import annotations

import os
import random
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import flows as reference
from bench_core import report, suite

from modora.addons.catalog.models.pricelist import PriceRequest
from modora.orm import SUPERUSER_ID, Command, Environment
from modora.orm.data_exchange import load_rows

PRODUCTS = int(os.environ.get("MODORA_BENCH_CATALOG_PRODUCTS", "100000"))
VARIANTS = 4
"""Of each product; so a fifth of the products are what they are variants of."""
BATCH = 5000
"""Rows of a request of the import page."""
LINES = 1000
LIMIT = 3
"""Above this many times its target a case fails."""

KINDS = ("Desk", "Chair", "Lamp", "Shelf", "Notebook", "Pen", "Bag", "Shirt", "Mug", "Cable")
STYLES = ("Oslo", "Lima", "Cairo", "Kyoto", "Quito", "Riyadh", "Turin", "Accra", "Bergen", "Porto")
MATERIALS = ("Oak", "Steel", "Linen", "Cotton", "Glass", "Bamboo", "Walnut", "Copper")
COLOURS = ("Red", "Blue", "Green", "Black")


def bench_catalog(url: str, suite_name: str) -> None:
    suite(suite_name)
    print(
        f"{suite_name}: {PRODUCTS:,} products, {PRODUCTS * VARIANTS // (VARIANTS + 1):,} variants"
    )
    with (
        tempfile.TemporaryDirectory(prefix="modora-catalog-") as folder,
        reference.shop_database(url, Path(folder), ["catalog"]) as registry,
    ):
        measure(registry, registry.database.dialect == "postgresql")


def rows_of() -> tuple[list[list[Any]], list[list[Any]]]:
    """The two files: products, and their variants with options, references and barcodes."""
    rng = random.Random(27)
    products, variants = [], []
    for i in range(PRODUCTS // (VARIANTS + 1)):
        name = f"{rng.choice(KINDS)} {rng.choice(STYLES)} {rng.choice(MATERIALS)} {i}"
        products.append([name, f"P{i:06d}", rng.randrange(100, 90_000) / 100, "Goods"])
        variants += [
            [name, f"Colour: {colour}", f"P{i:06d}-{n}", f"{4_000_000_000_000 + i * 10 + n}"]
            for n, colour in enumerate(COLOURS)
        ]
    return products, variants


def measure(registry: Any, analyze: bool) -> None:
    above: list[str] = []
    failed: list[str] = []

    def result(label: str, target: float, seconds: float) -> None:
        report(f"{label} (target {target:g} ms)", seconds)
        if seconds * 1000 > target:
            above.append(f"{label}: {seconds * 1000:.1f} ms, target {target:g} ms")
        if seconds * 1000 > LIMIT * target:
            failed.append(above[-1])

    products, variants = rows_of()
    with registry.environment() as env:
        env["catalog.category"].create({"name": "Goods"})
    start = time.perf_counter()
    for columns, rows in (
        (["name", "code", "price", "category_id"], products),
        (["parent_id", "options", "code", "barcode"], variants),
    ):
        for at in range(0, len(rows), BATCH):
            with registry.environment() as env:
                done = load_rows(env["catalog.product"], columns, rows[at : at + BATCH])
                assert not done["messages"], done["messages"][:3]
    result(f"importing {PRODUCTS:,} products", PRODUCTS * 3.0, time.perf_counter() - start)
    if analyze:
        with registry.cursor() as cr:
            cr.execute(reference.sql("ANALYZE"))
            cr.commit()

    with registry.cursor() as cr:
        root = Environment(cr, SUPERUSER_ID, {}, su=True)
        user = root["auth.user"].create({
            "name": "Reader", "login": "reader", "email": "reader@bench.example",
            "group_ids": [Command.set([root.ref("base.group_user").id])],
        })  # fmt: skip
        root.flush_all()
        env = Environment(cr, user.id, {"lang": "en_US"})
        product = env["catalog.product"]
        middle = len(products) // 2

        def fastest(run: Callable[[], Any], repeat: int = 10) -> float:
            times = []
            for _ in range(repeat):
                env.invalidate_all()
                begin = time.perf_counter()
                assert run()
                times.append(time.perf_counter() - begin)
            return min(times)

        def shown(text: str) -> Callable[[], Any]:
            """The list, searched as the client does it."""
            domain = [("display_name", "ilike", text)]
            return lambda: (
                product.search_read(domain, ["name", "code", "price"], limit=80),
                product.search_count(domain),
            )

        for label, run in {
            "a name typed in full": lambda: product.name_search(products[middle][0], limit=8),
            "two words of a name": lambda: product.name_search("oslo walnut", limit=8),
            "a word of 10,000 names": lambda: product.name_search("notebook", limit=8),
            "two letters": lambda: product.name_search("mu", limit=8),
            "a reference": lambda: product.name_search(products[middle][1], limit=8),
            "a barcode": lambda: product.name_search(variants[middle][3], limit=8),
            "a scanned barcode": lambda: product.find_by_code(variants[middle][3]),
            "a scanned reference": lambda: product.find_by_code(variants[middle][2].lower()),
            "nothing": lambda: [product.name_search("zzyzx", limit=8)],
            "the list of a reference": shown(products[middle][1]),
        }.items():
            result(f"finding {label}", 100, fastest(run))

        some = product.browse(
            sorted(
                random.Random(1).sample(product.search([("has_options", "=", False)]).ids, LINES)
            )
        )
        prices = root["catalog.pricelist"].create({"name": "Retailers"})
        root["catalog.price.rule"].create([
            *({"pricelist_id": prices.id, "product_id": p.id, "price": 5} for p in some[::2]),
            {"pricelist_id": prices.id, "method": "discount", "percent": 5},
        ])  # fmt: skip
        root.flush_all()
        requests = [PriceRequest(p, 2) for p in some]
        result(f"pricing {LINES:,} lines", 500, fastest(lambda: prices._prices(requests), 5))

        def document() -> Any:
            return root["catalog.price_check"].create({
                "pricelist_id": prices.id,
                "line_ids": [Command.create({"product_id": p.id}) for p in some],
            }).total  # fmt: skip

        result(f"a document of {LINES:,} lines, priced and taxed", 3000, fastest(document, 3))
        cr.rollback()

    if above:
        print("above target:\n  " + "\n  ".join(above))
    if failed:
        raise SystemExit(f"above {LIMIT} times the target:\n  " + "\n  ".join(failed))
