# SPDX-License-Identifier: Apache-2.0
"""Retention of messages (nothing is deleted until a period is set in Settings)."""

from modora.data import record

NOUPDATE = True  # administrators may change the schedule

RECORDS = [
    record("cron_message_gc", "sys.cron", name="Delete old messages of rooms",
           model="discuss.message", method="_gc", interval_number=1, interval_type="days"),
]  # fmt: skip
