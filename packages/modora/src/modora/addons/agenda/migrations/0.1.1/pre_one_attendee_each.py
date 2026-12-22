# SPDX-License-Identifier: Apache-2.0
"""A contact takes part in an event once (the index that says so comes with this version): each
upgrade had added the attendees of the demo meetings again. The first of them stays."""

from typing import Any

from modora.tools import sql


def migrate(env: Any, version: str) -> None:
    env.cr.execute(
        sql(
            "DELETE FROM agenda_attendee WHERE id NOT IN"
            " (SELECT min(id) FROM agenda_attendee GROUP BY event_id, contact_id)"
        )
    )
