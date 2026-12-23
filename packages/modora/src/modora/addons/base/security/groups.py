# SPDX-License-Identifier: Apache-2.0
"""Core groups: user types and administration."""

from modora.data import Command, record, ref

RECORDS = [
    record(
        "group_user",
        "auth.group",
        name="Internal user",
        category="User types",
        comment="Employees using the application.",
    ),
    record(
        "group_public",
        "auth.group",
        name="Public",
        category="User types",
        comment="Anonymous visitors of public pages.",
    ),
    record(
        "group_admin",
        "auth.group",
        name="Administrator",
        category="Administration",
        comment="Manages users, companies, modules and settings.",
        implied_ids=[Command.set([ref("group_user")])],
    ),
    record(
        "group_script",
        "auth.group",
        name="Write scripts",
        category="Administration",
        comment="Writes Python that runs on the server, when the server's configuration allows "
        "scripts. Whoever is in this group can do whatever the server can.",
        implied_ids=[Command.set([ref("group_user")])],
    ),
]
