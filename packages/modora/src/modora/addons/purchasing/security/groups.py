# SPDX-License-Identifier: Apache-2.0
"""Who sees which purchases: each group implies the one before."""

from modora.data import Command, record, ref

RECORDS = [
    record("group_own", "auth.group", name="Purchasing / Own orders", category="Purchasing",
           implied_ids=[Command.set([ref("base.group_user")])]),
    record("group_team", "auth.group", name="Purchasing / Team orders", category="Purchasing",
           implied_ids=[Command.set([ref("group_own")])]),
    record("group_all", "auth.group", name="Purchasing / All orders", category="Purchasing",
           implied_ids=[Command.set([ref("group_team")])]),
    record("group_manager", "auth.group", name="Purchasing / Manager", category="Purchasing",
           comment="Also deletes orders and keeps products and the prices of suppliers.",
           implied_ids=[Command.set([ref("group_all"), ref("catalog.group_products")])]),
    record("base.group_admin", "auth.group",
           implied_ids=[Command.link(ref("group_manager"))]),  # type: ignore[arg-type]
]  # fmt: skip
