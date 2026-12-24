# SPDX-License-Identifier: Apache-2.0
"""Who sees which deals: each group implies the one before."""

from modora.data import Command, record, ref

RECORDS = [
    record("group_own", "auth.group", name="CRM / Own deals", category="CRM",
           implied_ids=[Command.set([ref("base.group_user")])]),
    record("group_team", "auth.group", name="CRM / Team deals", category="CRM",
           implied_ids=[Command.set([ref("group_own")])]),
    record("group_all", "auth.group", name="CRM / All deals", category="CRM",
           implied_ids=[Command.set([ref("group_team")])]),
    record("group_manager", "auth.group", name="CRM / Manager", category="CRM",
           implied_ids=[Command.set([ref("group_all")])]),
    # administrators manage the CRM
    record("base.group_admin", "auth.group",
           implied_ids=[Command.link(ref("group_manager"))]),  # type: ignore[arg-type]
]  # fmt: skip
