# SPDX-License-Identifier: Apache-2.0
"""The demo user keeps the books (again after each upgrade)."""

from modora.data import Command, record, ref

RECORDS = [
    record("base.user_demo", "auth.user", group_ids=[Command.link(ref("group_bookkeeper"))]),  # type: ignore[arg-type]
]
