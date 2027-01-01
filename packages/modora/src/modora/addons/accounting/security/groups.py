# SPDX-License-Identifier: Apache-2.0
"""Who sees and keeps the books: each group implies the one before."""

from modora.data import Command, record, ref

RECORDS = [
    record("group_reader", "auth.group", name="Accounting / Read", category="Accounting",
           comment="Sees entries, accounts and checks, e.g. an auditor.",
           implied_ids=[Command.set([ref("base.group_user")])]),
    record("group_bookkeeper", "auth.group", name="Accounting / Bookkeeper", category="Accounting",
           comment="Writes, posts and reverses entries.",
           implied_ids=[Command.set([ref("group_reader")])]),
    record("group_manager", "auth.group", name="Accounting / Manager", category="Accounting",
           comment="Also accounts, journals and checks of the entries.",
           implied_ids=[Command.set([ref("group_bookkeeper")])]),
    record("base.group_admin", "auth.group",
           implied_ids=[Command.link(ref("group_manager"))]),  # type: ignore[arg-type]
]  # fmt: skip
