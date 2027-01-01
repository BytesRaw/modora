# SPDX-License-Identifier: Apache-2.0
"""The Accounting app."""

from modora.data import action, menu

LINES = ("list", "pivot", "graph", "form")
POSTED = {"search_defaults": ["posted"]}

RECORDS = [
    action("action_dashboard", "Overview", "accounting.entry", views=("dashboard",),
           path="accounting"),
    action("action_entries", "Entries", "accounting.entry",
           views=("list", "pivot", "graph", "form"), path="journal-entries"),
    action("action_lines", "Ledger", "accounting.entry.line", views=LINES, path="ledger",
           context=POSTED),
    action("action_account_lines", "Lines", "accounting.entry.line", views=LINES,
           path="account-lines", domain="[('account_id', '=', active_id)]", context=POSTED),
    action("action_contact_lines", "Ledger", "accounting.entry.line", views=LINES,
           path="contact-ledger", domain="[('contact_id', '=', active_id)]", context=POSTED),
    action("action_journal_entries", "Entries", "accounting.entry", views=("list", "form"),
           path="entries-of-journal", domain="[('journal_id', '=', active_id)]",
           context="{'default_journal_id': active_id}"),
    action("action_accounts", "Accounts", "accounting.account", views=("list", "form"),
           path="accounts"),
    action("action_journals", "Journals", "accounting.journal", views=("list", "form"),
           path="journals"),
    action("action_checks", "Checks", "accounting.check", views=("list", "form"),
           path="entry-checks"),
    action("action_reverse", "Reverse", "accounting.reverse", views=("form",), target="new"),
    menu("menu_accounting", "Accounting", sequence=28, icon="accounting/icons/app.svg",
         groups=["group_reader"]),
    menu("menu_dashboard", "Overview", parent="menu_accounting", action="action_dashboard",
         sequence=5),
    menu("menu_entries", "Entries", parent="menu_accounting", action="action_entries",
         sequence=10),
    menu("menu_lines", "Ledger", parent="menu_accounting", action="action_lines", sequence=20),
    menu("menu_accounts", "Accounts", parent="menu_accounting", action="action_accounts",
         sequence=30),
    menu("menu_configuration", "Configuration", parent="menu_accounting", sequence=90),
    menu("menu_journals", "Journals", parent="menu_configuration", action="action_journals",
         sequence=10),
    menu("menu_checks", "Checks", parent="menu_configuration", action="action_checks",
         sequence=20),
]  # fmt: skip
