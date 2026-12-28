# SPDX-License-Identifier: Apache-2.0
"""Scheduled actions of the agenda (loaded on install only: administrators adapt them)."""

from modora.data import record

NOUPDATE = True

RECORDS = [
    record("cron_series", "sys.cron", name="Make the next events of repeated ones",
           model="agenda.series", method="_cron_extend", interval_number=1,
           interval_type="days"),
    record("cron_remind", "sys.cron", name="Remind people of meetings",
           model="agenda.event", method="_cron_remind", interval_number=1,
           interval_type="minutes"),
]  # fmt: skip
