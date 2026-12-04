# SPDX-License-Identifier: Apache-2.0
"""Default activity kinds, and the scheduled actions of activities, cadences and digests.

Loaded on install only: administrators adapt the kinds and the schedule.
"""

from modora.data import record, ref

NOUPDATE = True

RECORDS = [
    record("kind_todo", "mail.activity.kind", name="To do", category="todo", icon="check",
           summary="To do", sequence=10),
    record("kind_email", "mail.activity.kind", name="Email", category="email", icon="mail",
           summary="Send an email", sequence=20),
    record("kind_meeting", "mail.activity.kind", name="Meeting", category="meeting",
           icon="users", summary="Meeting", delay_count=2, sequence=40),
    record("kind_follow_up", "mail.activity.kind", name="Follow up", category="todo",
           icon="repeat", summary="Follow up", delay_count=3, sequence=50),
    record("kind_call", "mail.activity.kind", name="Call", category="call", icon="phone",
           summary="Call", delay_count=1, sequence=30, next_kind_id=ref("kind_follow_up")),
    record("cron_cadence_check", "sys.cron", name="Stop cadences of records that left them",
           model="mail.cadence", method="_cron_check", interval_number=1,
           interval_type="hours"),
    record("cron_activity_due", "sys.cron", name="Notify activities due",
           model="mail.activity", method="_cron_due", interval_number=1,
           interval_type="hours"),
    record("cron_inbox_digest", "sys.cron", name="Send the daily notification digests",
           model="mail.inbox", method="_cron_digest", interval_number=1,
           interval_type="days"),
    record("cron_fetch_email", "sys.cron", name="Read incoming email (IMAP)",
           model="mail.route", method="_cron_fetch", interval_number=5,
           interval_type="minutes"),
]  # fmt: skip
