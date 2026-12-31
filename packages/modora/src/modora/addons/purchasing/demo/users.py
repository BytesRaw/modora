# SPDX-License-Identifier: Apache-2.0
"""The demo user buys, and sees all purchases (again after each upgrade)."""

from modora.data import Command, record, ref

RECORDS = [
    record("base.user_demo", "auth.user", group_ids=[Command.link(ref("group_all"))]),  # type: ignore[arg-type]
]
