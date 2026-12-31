# SPDX-License-Identifier: Apache-2.0
"""The Approvals app, and the rules in Settings."""

from modora.data import action, menu

RECORDS = [
    action("action_requests", "Approvals", "approval.request", views=("list", "form"),
           path="approvals", context={"search_defaults": ["to_decide"]}),
    action("action_mine", "My requests", "approval.request", views=("list", "form"),
           path="my-approval-requests", domain="[('requester_id', '=', uid)]"),
    action("action_refuse", "Refuse", "approval.refuse", views=("form",), target="new"),
    action("action_substitutes", "Substitutes", "approval.substitute", path="substitutes"),
    action("action_rules", "Approval rules", "approval.rule", path="approval-rules"),
    menu("menu_approvals", "Approvals", sequence=15, icon="approvals/icons/app.svg",
         groups=["group_app"]),
    menu("menu_requests", "Approvals", parent="menu_approvals", action="action_requests",
         sequence=10),
    menu("menu_mine", "My requests", parent="menu_approvals", action="action_mine", sequence=20),
    menu("menu_substitutes", "Substitutes", parent="menu_approvals", action="action_substitutes",
         sequence=30),
    menu("menu_rules", "Rules", parent="menu_approvals", action="action_rules", sequence=90,
         groups=["group_manager"]),
    menu("menu_settings_rules", "Approval rules", parent="base.menu_settings",
         action="action_rules", sequence=30, groups=["group_manager"]),
]  # fmt: skip
