# SPDX-License-Identifier: Apache-2.0
"""The app, shown as Calendar (a view type has that name, so the code says agenda)."""

from modora.data import action, menu

RECORDS = [
    action("action_events", "Calendar", "agenda.event", views=("calendar", "list", "activity", "form"),
           context={"search_defaults": ["confirmed"]}, path="agenda"),
    action("action_my_events", "My events", "agenda.event", views=("calendar", "list", "form"),
           context={"search_defaults": ["mine", "confirmed"]}, path="my-events"),
    action("action_contact_events", "Meetings", "agenda.event",
           views=("list", "calendar", "form"), path="contact-meetings",
           domain="[('attendee_ids.contact_id', '=', active_id)]",
           context="{'default_res_model': 'contact.contact', 'default_res_id': active_id}"),
    action("action_feed", "Calendar feed", "agenda.feed.link", views=("form",), target="new"),
    menu("menu_agenda", "Calendar", sequence=30, icon="agenda/icons/agenda.svg"),
    menu("menu_my_events", "My events", parent="menu_agenda", action="action_my_events",
         sequence=10),
    menu("menu_events", "Everyone", parent="menu_agenda", action="action_events", sequence=20),
    menu("menu_feed", "Calendar feed", parent="menu_agenda", action="action_feed", sequence=90),
]  # fmt: skip
