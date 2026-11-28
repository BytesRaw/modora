# SPDX-License-Identifier: Apache-2.0
"""The default company, the root, admin and public users, and the active language.

Loaded on install only: users rename the company, change the admin user and switch languages.
"""

from modora.data import Command, record, ref

NOUPDATE = True

RECORDS = [
    record("lang_en_US", "sys.lang", active=True),
    record("main_company", "org.company", name="My Company"),
    # the root user is created by the loader before any data (it owns every record)
    record(
        "user_root",
        "auth.user",
        lang="en_US",
        tz="UTC",
        company_id=ref("main_company"),
        company_ids=[Command.set([ref("main_company")])],
        group_ids=[Command.set([ref("group_admin")])],
    ),
    record(
        "user_admin",
        "auth.user",
        name="Administrator",
        login="admin",
        company_id=ref("main_company"),
        company_ids=[Command.set([ref("main_company")])],
        group_ids=[Command.set([ref("group_admin")])],
    ),
    # anonymous visitors of public pages act as this (inactive) user
    record(
        "user_public",
        "auth.user",
        name="Public user",
        login="__public__",
        active=False,
        company_id=ref("main_company"),
        company_ids=[Command.set([ref("main_company")])],
        group_ids=[Command.set([ref("group_public")])],
    ),
]
