# SPDX-License-Identifier: Apache-2.0
"""The Contacts app."""

from modora.data import action, menu

RECORDS = [
    action("action_contacts", "Contacts", "contact.contact", views=("kanban", "list", "form"),
           path="contacts"),
    action("action_company_contacts", "Contacts of the company", "contact.contact",
           views=("list", "kanban", "form"), path="company-contacts",
           domain="[('parent_id', '=', active_id)]",
           context="{'default_parent_id': active_id}"),
    action("action_tags", "Contact tags", "contact.tag", path="contact-tags"),
    action("action_industries", "Industries", "contact.industry", path="industries"),
    action("action_merge", "Merge contacts", "contact.merge", views=("form",),
           path="merge-contacts", target="new"),
    menu("menu_root", "Contacts", sequence=20, icon="contact/icons/app.svg"),
    menu("menu_contacts", "Contacts", parent="menu_root", action="action_contacts", sequence=10),
    menu("menu_configuration", "Configuration", parent="menu_root", sequence=90),
    menu("menu_tags", "Tags", parent="menu_configuration", action="action_tags", sequence=10),
    menu("menu_industries", "Industries", parent="menu_configuration",
         action="action_industries", sequence=15),
    menu("menu_countries", "Countries", parent="menu_configuration",
         action="locale.action_countries", sequence=20),
]  # fmt: skip
