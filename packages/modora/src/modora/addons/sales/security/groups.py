# SPDX-License-Identifier: Apache-2.0
"""Who sees which quotations and orders: each group implies the one before."""

from modora.data import Command, record, ref

RECORDS = [
    record("group_own", "auth.group", name="Sales / Own orders", category="Sales",
           implied_ids=[Command.set([ref("base.group_user")])]),
    record("group_team", "auth.group", name="Sales / Team orders", category="Sales",
           implied_ids=[Command.set([ref("group_own")])]),
    record("group_all", "auth.group", name="Sales / All orders", category="Sales",
           implied_ids=[Command.set([ref("group_team")])]),
    record("group_manager", "auth.group", name="Sales / Manager", category="Sales",
           comment="Also templates, targets, and costs and margins.",
           implied_ids=[Command.set([ref("group_all"), ref("catalog.group_products")])]),
    record("base.group_admin", "auth.group",
           implied_ids=[Command.link(ref("group_manager"))]),  # type: ignore[arg-type]
]  # fmt: skip
