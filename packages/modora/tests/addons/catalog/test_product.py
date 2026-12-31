# SPDX-License-Identifier: Apache-2.0
"""P27.2: products, their variants, units, packages, and how they are found and imported."""

from __future__ import annotations

import pytest

from modora.exceptions import AccessError, UserError, ValidationError
from modora.orm import Command
from modora.orm.data_exchange import export_rows, load_rows
from modora.tests import assert_query_count


def names(product, text, **kwargs):
    return [name for _id, name in product.name_search(text, **kwargs)]


# ---------------------------------------------------------------- variants
def test_a_variant_is_made_when_it_is_first_used(env, shirt):
    product = shirt.product
    assert product.has_options and not product.variant_ids
    choices = [(product, shirt.red | shirt.m), (product, shirt.red | shirt.large),
               (product, shirt.m | shirt.red)]  # fmt: skip
    first, second, third = product._variants(choices)
    assert first == third != second
    assert (first.name, second.name) == ("T-shirt (Red, M)", "T-shirt (Red, L)")
    assert (first.price, second.price) == (10, 12)
    assert first.options == "Colour: Red, Size: M"
    assert product.variant_ids == first | second
    assert product._variants(choices[:1]) == [first]  # the next time it exists


def test_variants_of_a_batch_are_made_with_the_same_number_of_queries(env, shirt):
    product = shirt.product

    def pairs(colours, sizes):
        return [(product, colour | size) for colour in colours for size in sizes]

    product._variants(pairs([shirt.red], [shirt.m]))
    env.flush_all()
    values = env["catalog.attribute.value"].create(
        [{"name": f"C{i}", "attribute_id": shirt.red.attribute_id.id} for i in range(40)]
    )
    product.attribute_ids[0].value_ids = [Command.link(id_) for id_ in values.ids]
    env.flush_all()
    counts = []
    for some in (values[:2], values[2:]):
        env.invalidate_all()
        before = env.cr.query_count
        with assert_query_count(env.cr, 1000, exact=False):
            product._variants(pairs(some, [shirt.m]))
            env.flush_all()
        counts.append(env.cr.query_count - before)
    assert counts[1] <= counts[0] + 1, counts


def test_options_have_to_be_complete_and_offered(env, shirt):
    product = shirt.product
    with pytest.raises(UserError, match="Choose Size of T-shirt"):
        product._variants([(product, shirt.red)])
    green = env["catalog.attribute.value"].create(
        {"name": "Green", "attribute_id": shirt.red.attribute_id.id}
    )
    with pytest.raises(UserError, match="does not come in"):
        product._variants([(product, green | shirt.m)])


def test_what_is_shared_follows_the_product(env, shirt, taxes):
    product = shirt.product
    (variant,) = product._variants([(product, shirt.blue | shirt.large)])
    category = env["catalog.category"].create({"name": "Clothing"})
    product.write({
        "name": "Shirt", "price": 11.5, "category_id": category.id, "can_buy": False,
        "sale_tax_ids": [Command.set(taxes.low.ids)],
    })  # fmt: skip
    assert variant.name == "Shirt (Blue, L)" and variant.price == 13.5
    assert variant.category_id == category and not variant.can_buy
    assert variant.sale_tax_ids == taxes.low
    product.extra_ids.amount = 3
    assert variant.price == 14.5
    product.extra_ids.unlink()
    assert variant.price == 11.5
    shirt.blue.name = "Navy"
    assert variant.name == "Shirt (Navy, L)" and variant.options == "Colour: Navy, Size: L"
    variant.write({"code": "SH-NL", "barcode": " 40 06381333931 ", "cost": 4})
    assert variant.barcode == "4006381333931" and product.code == "TS"
    with pytest.raises(UserError, match="change the product it is a variant of"):
        variant.write({"price": 5})
    variant.write({"price": 11.5, "name": variant.name})  # as a form sends them, unchanged
    product.active = False
    assert not variant.active


def test_a_used_value_stays(env, shirt):
    shirt.product._variants([(shirt.product, shirt.red | shirt.m)])
    with pytest.raises(UserError, match="uses this value"):
        shirt.red.unlink()


# ---------------------------------------------------------------- units and packages
def test_units_convert_within_their_base(env):
    dozen, piece, gram, kilo = (
        env.ref(f"catalog.unit_{key}") for key in ("dozen", "piece", "gram", "kilogram")
    )
    assert dozen._convert(2.5, piece) == 30 and piece._convert(30, dozen) == 2.5
    assert gram._convert(1234, kilo) == 1.234 and kilo._convert(0.1 + 0.2, gram) == 300
    with pytest.raises(UserError, match="cannot be converted"):
        gram._convert(1, piece)
    with pytest.raises(ValidationError, match="must be a base unit"):
        env["catalog.unit"].create({"name": "Gross", "base_id": dozen.id, "factor": 12})
    with pytest.raises(ValidationError, match="its factor is 1"):
        env["catalog.unit"].create({"name": "Odd", "factor": 3})


def test_a_barcode_stands_for_one_thing(env):
    paper = env["catalog.product"].create({
        "name": "Paper", "barcode": "111", "code": "P-1",
        "package_ids": [Command.create({"name": "Box", "quantity": 5, "barcode": "222"})],
    })  # fmt: skip
    find = env["catalog.product"].find_by_code
    assert find("111")["quantity"] == 1 and find("p-1")["id"] == paper.id
    assert find(" 2 22") == {
        "id": paper.id, "name": "[P-1] Paper", "quantity": 5.0, "package": "Box",
    }  # fmt: skip
    assert find("333") is None and find("") is None
    with pytest.raises(ValidationError, match="that of a package of Paper"):
        env["catalog.product"].create({"name": "Pen", "barcode": "222"})
    with pytest.raises(ValidationError, match="that of Paper"):
        paper.package_ids.write({"barcode": "111"})


def test_a_bundle_holds_products(env, shirt):
    lamp, desk = env["catalog.product"].create(
        [{"name": "Lamp", "price": 39.9}, {"name": "Desk", "price": 420}]
    )
    bundle = env["catalog.product"].create({
        "name": "Workplace", "kind": "bundle", "price": 440,
        "item_ids": [Command.create({"product_id": desk.id}),
                     Command.create({"product_id": lamp.id, "quantity": 2})],
    })  # fmt: skip
    assert bundle.parts_price == 499.8
    for product, message in ((bundle, "does not hold another"), (shirt.product, "a variant of")):
        with pytest.raises(ValidationError, match=message):
            bundle.write({"item_ids": [Command.create({"product_id": product.id})]})


def test_categories_are_paths(env):
    hot = env["catalog.category"].browse(env["catalog.category"].name_create("Drinks / Hot")[0])
    assert hot.full_name == "Drinks / Hot" and hot.parent_id.name == "Drinks"
    assert env["catalog.category"].name_create("drinks/hot")[0] == hot.id
    env["catalog.product"].create([{"name": "Tea", "category_id": hot.id},
                                   {"name": "Water", "category_id": hot.parent_id.id}])  # fmt: skip
    assert (hot.parent_id.product_count, hot.product_count) == (2, 1)
    hot.parent_id.name = "Beverages"
    assert hot.full_name == "Beverages / Hot"
    with pytest.raises(ValidationError, match="cannot be in itself"):
        hot.parent_id.parent_id = hot


# ---------------------------------------------------------------- finding
def test_found_by_name_reference_and_codes(env, shirt):
    Product = env["catalog.product"]
    cedar = env["contact.contact"].create({"name": "Cedar", "is_company": True})
    paper, pen, _other = Product.create([
        {"name": "Printer paper", "code": "PAPER-A4", "barcode": "4006381333962",
         "supplier_ids": [Command.create({"contact_id": cedar.id, "code": "CS-1"})],
         "package_ids": [Command.create({"name": "Box", "barcode": "999", "quantity": 5})]},
        {"name": "Pen", "code": "PEN"},
        {"name": "Wallpaper", "code": "CS-1x"},
    ])  # fmt: skip
    env.flush_all()
    assert names(Product, "paper") == ["[PAPER-A4] Printer paper", "[CS-1x] Wallpaper"]
    assert names(Product, "paper print") == ["[PAPER-A4] Printer paper"]
    assert names(Product, "pe") == ["[PEN] Pen"]  # too short for the index: how it begins
    assert names(Product, "pen") == ["[PEN] Pen"]
    for code in ("4006381333962", "999"):
        assert names(Product, code) == ["[PAPER-A4] Printer paper"]
    assert names(Product, "CS-1") == ["[PAPER-A4] Printer paper", "[CS-1x] Wallpaper"]
    assert names(Product, "paper", domain=[("id", "!=", paper.id)]) == ["[CS-1x] Wallpaper"]
    assert Product.search([("display_name", "ilike", "PEN")]) == pen


# ---------------------------------------------------------------- import and export
def test_variants_are_imported_with_their_options(env):
    Product = env["catalog.product"]
    category = env["catalog.category"].browse(env["catalog.category"].name_create("Clothes")[0])
    found = load_rows(Product, ["name", "code", "price", "category_id"],
                      [["Cap", "CAP", 9, "Clothes"], ["Scarf", "SCARF", 15, "Clothes"]])  # fmt: skip
    assert found["created"] == 2, found
    columns = ["parent_id", "options", "code", "barcode"]
    rows = [["Cap", "Colour: Red", "CAP-R", "1"], ["Cap", "colour: blue", "CAP-B", "2"],
            ["Scarf", "Colour: Red, Length: Long", "SC-RL", "3"]]  # fmt: skip
    found = load_rows(Product, columns, rows)
    assert found["created"] == 3, found
    variants = Product.browse(found["ids"])
    assert variants.mapped("name") == ["Cap (Red)", "Cap (blue)", "Scarf (Red, Long)"]
    assert variants.mapped("category_id") == category and variants[0].price == 9
    assert env["catalog.attribute"].search([]).mapped("name") == ["Colour", "Length"]
    assert export_rows(variants[:1], columns) == [["[CAP] Cap", "Colour: Red", "CAP-R", "1"]]
    found = load_rows(Product, columns, [["[CAP] Cap", "Colour: Green", "CAP-G", "4"],
                                         ["CAP", "Colour: Black", "CAP-K", "5"]])  # fmt: skip
    assert Product.browse(found["ids"]).mapped("name") == ["Cap (Green)", "Cap (Black)"]
    for row, message in ((["Cap", "Red", "X", "9"], "Options are written"),
                         (["Cap", None, "X", "9"], "Give the options")):  # fmt: skip
        (error,) = load_rows(Product, columns, [row])["messages"]
        assert message in error["message"]
    with pytest.raises(UserError, match="no product it is a variant of"):
        Product.create({"name": "Hat", "options": "Colour: Red"})


# ---------------------------------------------------------------- who may do what
def test_only_editors_see_costs_and_change_products(env, shirt, people):
    product = shirt.product
    product.cost = 4
    seen = product.with_user(people.reader)
    assert seen.price == 10 and "cost" not in seen.fields_get()
    with pytest.raises(AccessError):
        seen.read(["cost"])
    with pytest.raises(AccessError):
        seen.write({"name": "Mine"})
    # who sells may still use a variant nobody used before
    (variant,) = seen._variants([(seen, (shirt.red | shirt.m).with_user(people.reader))])
    assert variant.name == "T-shirt (Red, M)"
    product.with_user(people.editor).write({"price": 11, "cost": 5})
    with pytest.raises(AccessError):
        env["catalog.tax"].with_user(people.editor).create({"name": "Mine"})
    env["catalog.tax"].with_user(people.manager).create({"name": "Theirs", "rate": 3})


def test_short_texts_and_references_in_any_case(env):
    Product = env["catalog.product"]
    Product.create([{"name": "Blue mug", "code": "Mg-1"}, {"name": "Hummus", "code": "H 7"},
                    {"name": "Mustard", "code": "mu"}])  # fmt: skip
    env.flush_all()
    # how a word begins, not what is in it; what has this reference comes first
    assert names(Product, "mu") == ["[mu] Mustard", "[Mg-1] Blue mug"]
    assert names(Product, "MU") == ["[mu] Mustard", "[Mg-1] Blue mug"]
    assert names(Product, "b m") == ["[Mg-1] Blue mug"]
    assert Product.find_by_code("mG-1")["name"] == "[Mg-1] Blue mug"
    assert Product.find_by_code("h  7")["name"] == "[H 7] Hummus"
    assert Product.find_by_code("Mg") is None and names(Product, "%") == []
