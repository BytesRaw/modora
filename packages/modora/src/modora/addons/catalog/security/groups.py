# SPDX-License-Identifier: Apache-2.0
"""Who edits the catalogue, and the groups that switch its features on (Settings)."""

from modora.data import Command, record, ref

RECORDS = [
    record("group_products", "auth.group", name="Catalogue / Products", category="Catalogue",
           comment="Edits products and sees what they cost.",
           implied_ids=[Command.set([ref("base.group_user")])]),
    record("group_manager", "auth.group", name="Catalogue / Prices and taxes",
           category="Catalogue", comment="Also price lists, taxes, units and attributes.",
           implied_ids=[Command.set([ref("group_products")])]),
    record("group_variants", "auth.group", name="Products with variants", category="Technical",
           comment="Settings > Catalogue > Variants."),
    record("group_packages", "auth.group", name="Packages of products", category="Technical",
           comment="Settings > Catalogue > Packages."),
    record("group_pricelists", "auth.group", name="Price lists", category="Technical",
           comment="Settings > Catalogue > Price lists."),
    record("base.group_admin", "auth.group",
           implied_ids=[Command.link(ref("group_manager"))]),  # type: ignore[arg-type]
]  # fmt: skip
