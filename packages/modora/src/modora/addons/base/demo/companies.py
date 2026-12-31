# SPDX-License-Identifier: Apache-2.0
"""Two companies with branches, and who works in them: the administrator everywhere, the demo user
in the first company and its branches. A branch in another country has its own working week."""

from datetime import date
from typing import Any

from modora.data import Command, record, ref

_admin, _demo = Command.link(ref("user_admin")), Command.link(ref("user_demo"))  # type: ignore[arg-type]
_year = date.today().year


def _days(schedule: str, *days: tuple[str, str, int, int]) -> list[Any]:
    """Holidays of this year and the next."""
    return [
        record(f"holiday_{key}_{'next' if year > _year else 'this'}", "org.schedule.holiday",
               schedule_id=ref(schedule), name=name, date_from=f"{year}-{month:02}-{day:02}")
        for key, name, month, day in days for year in (_year, _year + 1)
    ]  # fmt: skip


RECORDS = [
    record("company_north", "org.company", name="North Branch", sequence=20,
           parent_id=ref("main_company"), email="north@example.com", user_ids=[_admin, _demo]),
    record("company_south", "org.company", name="South Branch", sequence=21,
           parent_id=ref("main_company"), email="south@example.com", user_ids=[_admin, _demo]),
    record("company_harbour", "org.company", name="Harbour Trading", sequence=30,
           email="office@harbour.example", website="https://harbour.example",
           company_registry="HT-20417", user_ids=[_admin]),
    record("schedule_jeddah", "org.schedule", name="Sunday to Thursday", tz="Asia/Riyadh"),
    *(record(f"hours_jeddah_{weekday}", "org.schedule.hours", schedule_id=ref("schedule_jeddah"),
             weekday=weekday, hour_from=9, hour_to=17) for weekday in ("6", "0", "1", "2", "3")),
    *_days("schedule_jeddah", ("founding", "Founding Day", 2, 22),
           ("national", "National Day", 9, 23)),
    record("company_harbour_jeddah", "org.company", name="Harbour Jeddah", sequence=31,
           parent_id=ref("company_harbour"), email="jeddah@harbour.example",
           schedule_id=ref("schedule_jeddah"), user_ids=[_admin]),
    record("schedule_jeddah", "org.schedule", company_id=ref("company_harbour_jeddah")),
    *_days("schedule_standard", ("new_year", "New Year's Day", 1, 1),
           ("christmas", "Christmas Day", 12, 25)),
]  # fmt: skip
