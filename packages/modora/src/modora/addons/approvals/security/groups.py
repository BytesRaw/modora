# SPDX-License-Identifier: Apache-2.0
"""Who writes the rules, and the group that shows the app once there is one."""

from modora.data import Command, record, ref

RECORDS = [
    record("group_app", "auth.group", name="Approvals are used", category="Technical",
           comment="Every user has it from the first approval rule on."),
    record("group_manager", "auth.group", name="Approvals / Rules", category="Approvals",
           comment="Writes the rules and sees every request. Decides only what a rule asks them.",
           implied_ids=[Command.set([ref("base.group_user"), ref("group_app")])]),
    record("base.group_admin", "auth.group",
           implied_ids=[Command.link(ref("group_manager"))]),  # type: ignore[arg-type]
]  # fmt: skip
