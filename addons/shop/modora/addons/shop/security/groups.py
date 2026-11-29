# SPDX-License-Identifier: Apache-2.0
"""Shop groups: users sell, managers also approve what users may not (shop_discount)."""

from modora.data import Command, record, ref

RECORDS = [
    record("group_shop_user", "auth.group", name="Shop / User", category="Shop",
           implied_ids=[Command.set([ref("base.group_user")])]),
    record("group_shop_manager", "auth.group", name="Shop / Manager", category="Shop",
           implied_ids=[Command.set([ref("group_shop_user")])]),
    # administrators manage the shop
    record("base.group_admin", "auth.group",
           implied_ids=[Command.link(ref("group_shop_manager"))]),  # type: ignore[arg-type]
]  # fmt: skip
