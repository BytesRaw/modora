# SPDX-License-Identifier: Apache-2.0
"""Retention of AI runs and chats."""

from modora.data import record

NOUPDATE = True  # administrators may change the schedules

RECORDS = [
    record("cron_run_gc", "sys.cron", name="Delete old AI runs", model="ai.run",
           method="_gc", interval_number=1, interval_type="days"),
    record("cron_chat_gc", "sys.cron", name="Delete old chats with Ora", model="ai.chat",
           method="_gc", interval_number=1, interval_type="days"),
    record("cron_document_gc", "sys.cron", name="Forget texts of deleted files", model="ai.document",
           method="_gc", interval_number=1, interval_type="days"),
]  # fmt: skip
