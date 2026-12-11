# SPDX-License-Identifier: Apache-2.0
"""Groups of the ``ai`` addon: who may talk to Ora, and who configures it. Internal users get
``group_user`` on install (Settings > AI turns it off)."""

from modora.data import Command, record, ref

RECORDS = [
    record("group_user", "auth.group", name="AI / User", category="AI",
           comment="Talks to Ora, the assistant, within their own rights."),
    record("group_manager", "auth.group", name="AI / Manager", category="AI",
           comment="Configures providers, models and budgets; sees everyone's usage.",
           implied_ids=[Command.set([ref("group_user")])]),
    record("base.group_admin", "auth.group",
           implied_ids=[Command.link(ref("group_manager"))]),  # type: ignore[arg-type]
]  # fmt: skip
