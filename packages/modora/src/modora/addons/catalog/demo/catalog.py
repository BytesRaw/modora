# SPDX-License-Identifier: Apache-2.0
"""A small shop for offices: products of every kind, taxes, and prices for a customer."""

from modora.data import Command, record, ref


def product(key: str, name: str, code: str, price: float, cost: float, category: str, **values):  # type: ignore[no-untyped-def]
    values.setdefault("unit_id", ref("unit_piece"))
    return record(f"product_{key}", "catalog.product", name=name, code=code, price=price,
                  cost=cost, category_id=ref(f"category_{category}"), **values)  # fmt: skip


RECORDS = [
    # everything switched on, so that there is something to see
    record("base.group_user", "auth.group", implied_ids=[
        ("link", ref("group_variants"), 0), ("link", ref("group_packages"), 0),
        ("link", ref("group_pricelists"), 0),
    ]),
    # a field made without code, as in Settings > Custom fields
    record("field_warranty", "sys.custom_field", model="catalog.product", string="Warranty (months)",
           name="custom_warranty", field_type="integer", help="How long we repair it for free."),
    record("tax_vat", "catalog.tax", name="VAT 15%", rate=15, use="both", sequence=10),
    record("tax_vat_reduced", "catalog.tax", name="VAT 5%", rate=5, use="both", sequence=11),
    record("tax_deposit", "catalog.tax", name="Bottle deposit", kind="fixed", amount=0.25,
           use="sale", sequence=20),
    record("base.main_company", "org.company", sale_tax_id=ref("tax_vat"),  # type: ignore[arg-type]
           purchase_tax_id=ref("tax_vat")),
    record("category_office", "catalog.category", name="Office"),
    record("category_furniture", "catalog.category", name="Furniture",
           parent_id=ref("category_office")),
    record("category_supplies", "catalog.category", name="Supplies",
           parent_id=ref("category_office")),
    record("category_clothing", "catalog.category", name="Clothing"),
    record("category_drinks", "catalog.category", name="Drinks"),
    record("category_services", "catalog.category", name="Services"),
    record("attribute_colour", "catalog.attribute", name="Colour", sequence=10),
    record("attribute_size", "catalog.attribute", name="Size", sequence=20),
    *[record(f"colour_{key}", "catalog.attribute.value", name=name, sequence=10 * i,
             attribute_id=ref("attribute_colour"))
      for i, (key, name) in enumerate(
          [("black", "Black"), ("white", "White"), ("blue", "Blue")], 1)],
    *[record(f"size_{key}", "catalog.attribute.value", name=key.upper(), sequence=10 * i,
             attribute_id=ref("attribute_size"))
      for i, key in enumerate(["s", "m", "l", "xl"], 1)],
    product("desk", "Standing desk", "DESK-01", 420, 260, "furniture", barcode="4006381333931",
            custom_warranty=60, description="Height 70 to 120 cm, 160 by 80 cm."),
    product("chair", "Office chair", "CHAIR-01", 189, 110, "furniture", barcode="4006381333948",
            custom_warranty=36),
    product("lamp", "Desk lamp", "LAMP-01", 39.9, 18.5, "furniture", barcode="4006381333955",
            custom_warranty=24),
    product("paper", "Printer paper, 500 sheets", "PAPER-A4", 4.95, 2.8, "supplies",
            barcode="4006381333962"),
    product("pen", "Ballpoint pen", "PEN-BLUE", 1.2, 0.35, "supplies", barcode="4006381333979"),
    product("water", "Mineral water, 1 l", "WATER-1L", 0.9, 0.3, "drinks",
            barcode="4006381333986",
            sale_tax_ids=[Command.set([ref("tax_vat_reduced"), ref("tax_deposit")])]),
    product("coffee", "Coffee beans", "COFFEE", 18.5, 9.75, "drinks", unit_id=ref("unit_kilogram"),
            sale_tax_ids=[Command.set([ref("tax_vat_reduced")])]),
    product("shirt", "T-shirt", "SHIRT", 14, 5.5, "clothing"),
    product("setup", "Workplace setup", "SETUP", 85, 0, "services", kind="service",
            unit_id=ref("unit_hour"), can_buy=False),
    product("workplace", "Complete workplace", "WORKPLACE", 599, 388.5, "furniture",
            kind="bundle"),
    *[record(f"part_{key}", "catalog.bundle.item", bundle_id=ref("product_workplace"),
             product_id=ref(f"product_{key}"), quantity=1, sequence=10 * i)
      for i, key in enumerate(["desk", "chair", "lamp"], 1)],
    record("shirt_colours", "catalog.product.attribute", product_id=ref("product_shirt"),
           attribute_id=ref("attribute_colour"),
           value_ids=[Command.set([ref("colour_black"), ref("colour_white"), ref("colour_blue")])]),
    record("shirt_sizes", "catalog.product.attribute", product_id=ref("product_shirt"),
           attribute_id=ref("attribute_size"),
           value_ids=[Command.set([ref(f"size_{key}") for key in ("s", "m", "l", "xl")])]),
    record("shirt_xl", "catalog.product.extra", product_id=ref("product_shirt"),
           value_id=ref("size_xl"), amount=2),
    *[record(f"product_shirt_{colour}_{size}", "catalog.product", parent_id=ref("product_shirt"),
             code=f"SHIRT-{colour[:2].upper()}-{size.upper()}",
             value_ids=[Command.set([ref(f"colour_{colour}"), ref(f"size_{size}")])])
      for colour, size in [("black", "m"), ("black", "xl"), ("white", "l")]],
    record("package_paper", "catalog.package", product_id=ref("product_paper"), name="Box of 5",
           quantity=5, barcode="4006381334006"),
    record("package_water", "catalog.package", product_id=ref("product_water"), name="Crate of 12",
           quantity=12, barcode="4006381334013"),
    record("supplier_desk", "catalog.supplier", product_id=ref("product_desk"),
           contact_id=ref("contact.company_cedar"), code="CS-7781", price=255, days=14),
    record("supplier_paper", "catalog.supplier", product_id=ref("product_paper"),
           contact_id=ref("contact.company_cedar"), code="CS-1200", price=2.75, min_quantity=100,
           days=3),
    record("rule_export", "catalog.tax.rule", name="Export: no tax", area="abroad",
           customer="any", note="Export, not subject to VAT", active=False),
    record("pricelist_partners", "catalog.pricelist", name="Partners"),
    record("price_supplies", "catalog.price.rule", pricelist_id=ref("pricelist_partners"),
           category_id=ref("category_supplies"), method="discount", percent=10, sequence=10),
    record("price_paper", "catalog.price.rule", pricelist_id=ref("pricelist_partners"),
           product_id=ref("product_paper"), min_quantity=50, method="price", price=4.2,
           sequence=20),
    record("price_furniture", "catalog.price.rule", pricelist_id=ref("pricelist_partners"),
           category_id=ref("category_furniture"), method="margin", percent=40, round_to=0.5,
           sequence=30),
    # another company: its own tax, price list in its currency, and a product only it sells
    record("tax_harbour", "catalog.tax", name="VAT 20% (Harbour)", rate=20, use="both",
           company_id=ref("base.company_harbour"), sequence=30),
    record("pricelist_harbour", "catalog.pricelist", name="Harbour, in euros", sequence=20,
           currency_id=ref("locale.currency_EUR"), company_id=ref("base.company_harbour")),
    record("price_harbour_chair", "catalog.price.rule", pricelist_id=ref("pricelist_harbour"),
           product_id=ref("product_chair"), method="price", price=179, sequence=10),
    record("price_harbour_office", "catalog.price.rule", pricelist_id=ref("pricelist_harbour"),
           category_id=ref("category_office"), method="discount", percent=5, sequence=20),
    record("base.company_harbour", "org.company", sale_tax_id=ref("tax_harbour"),
           purchase_tax_id=ref("tax_harbour"), pricelist_id=ref("pricelist_harbour")),
    *[record(f"base.company_{key}", "org.company", sale_tax_id=ref("tax_vat"),
             purchase_tax_id=ref("tax_vat")) for key in ("north", "south", "harbour_jeddah")],
    product("rope", "Mooring rope, 50 m", "ROPE-50", 95, 52, "supplies",
            company_id=ref("base.company_harbour"),
            sale_tax_ids=[Command.set([ref("tax_harbour")])],
            purchase_tax_ids=[Command.set([ref("tax_harbour")])]),
    record("contact.company_bluefin", "contact.contact",  # type: ignore[arg-type]
           pricelist_id=ref("pricelist_partners")),
]  # fmt: skip
