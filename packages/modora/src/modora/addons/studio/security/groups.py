# SPDX-License-Identifier: Apache-2.0
"""Who may change screens for everyone: administrators, unless the group is taken from them."""

from modora.data import Command, record, ref

RECORDS = [
    record(
        "group_studio",
        "auth.group",
        name="Customize screens",
        category="Administration",
        comment="Changes forms, lists, searches and menus for everyone, in the studio.",
        implied_ids=[Command.set([ref("base.group_user")])],
    ),
    record(
        "base.group_admin",
        "auth.group",
        implied_ids=[Command.link(ref("group_studio"))],  # type: ignore[arg-type]
    ),
]
