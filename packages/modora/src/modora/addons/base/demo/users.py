# SPDX-License-Identifier: Apache-2.0
"""A demo user without administration rights (login ``demo``, password ``demo``)."""

from modora.data import Command, record, ref

RECORDS = [
    record(
        "user_demo",
        "auth.user",
        name="Demo User",
        login="demo",
        email="demo@example.com",
        password="demo",
        company_id=ref("main_company"),
        company_ids=[Command.set([ref("main_company")])],
        group_ids=[Command.link(ref("group_user"))],  # type: ignore[arg-type]  # (keeps others)
    ),
]
