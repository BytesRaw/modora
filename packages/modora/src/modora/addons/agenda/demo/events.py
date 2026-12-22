# SPDX-License-Identifier: Apache-2.0
"""Demo meetings, around the day of the installation."""

from datetime import timedelta

from modora.data import Command, record, ref
from modora.orm import fields

NOUPDATE = True  # an upgrade would add the attendees again and move the meetings to its week

_monday = fields.Datetime.now().replace(hour=0, minute=0, second=0)
_monday -= timedelta(days=_monday.weekday())


def _at(day: int, hour: int, minute: int = 0) -> str:
    return f"{_monday + timedelta(days=day, hours=hour, minutes=minute):%Y-%m-%d %H:%M:%S}"


RECORDS = [
    record("event_team", "agenda.event", name="Team meeting", start=_at(0, 9), stop=_at(0, 9, 30),
           place="Meeting room", user_id=ref("base.user_admin"), tz="UTC", repeat="weekly",
           repeat_end="count", repeat_count=12,
           attendee_ids=[Command.create({"contact_id": ref("contact.person_alice")})]),
    record("event_offer", "agenda.event", name="Go through the offer", start=_at(2, 13),
           stop=_at(2, 14), url="https://meet.example/offer", user_id=ref("base.user_demo"), tz="UTC",
           res_model="contact.contact", res_id=ref("contact.person_alice"),
           attendee_ids=[Command.create({"contact_id": ref("contact.person_alice")})]),
    record("event_fair", "agenda.event", name="Trade fair", start=_at(3, 0), stop=_at(4, 0),
           all_day=True, place="Lyon", user_id=ref("base.user_demo"), tz="UTC"),
]  # fmt: skip
