# SPDX-License-Identifier: Apache-2.0
"""The standard working schedule: Monday to Friday, 08:00-12:00 and 13:00-17:00.

Loaded on install only: companies adapt it (time zone, hours, holidays).
"""

from modora.data import Command, record

NOUPDATE = True

RECORDS = [
    record(
        "schedule_standard",
        "org.schedule",
        name="Standard 40 hours",
        tz="UTC",
        hours_ids=[
            Command.create({"weekday": str(day), "hour_from": start, "hour_to": end})
            for day in range(5)
            for start, end in ((8.0, 12.0), (13.0, 17.0))
        ],
    ),
]
