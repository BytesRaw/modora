# SPDX-License-Identifier: Apache-2.0
"""The demo user sees all deals (again after each upgrade, unlike the sample deals)."""

from modora.data import Command, record, ref

RECORDS = [
    record("base.user_demo", "auth.user", group_ids=[Command.link(ref("crm.group_all"))]),  # type: ignore[arg-type]
]
