# SPDX-License-Identifier: Apache-2.0
"""Ora's user (the author of its messages; it never signs in) and Ora for every internal user.
Loaded on install only: the name and the choice are edited in Settings."""

from modora.data import Command, record, ref

NOUPDATE = True

RECORDS = [
    record("user_ora", "auth.user", name="Ora", login="__ora__", active=False,
           company_id=ref("base.main_company"),
           company_ids=[Command.set([ref("base.main_company")])]),
    record("base.group_user", "auth.group",
           implied_ids=[Command.link(ref("group_user"))]),  # type: ignore[arg-type]
]  # fmt: skip
