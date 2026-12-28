# SPDX-License-Identifier: Apache-2.0
"""Scheduled maintenance of the framework tables (run by ``modora jobs`` workers)."""

from modora.data import record

NOUPDATE = True  # administrators may change the schedules


def _cron(xml_id: str, name: str, model: str, method: str, number: int, kind: str):
    return record(xml_id, "sys.cron", name=name, model=model, method=method,
                  interval_number=number, interval_type=kind)  # fmt: skip


RECORDS = [
    _cron("cron_backup", "Back up the database", "sys.backup", "_cron_run", 1, "hours"),
    _cron("cron_bus_gc", "Delete old bus messages", "sys.bus", "_gc", 1, "hours"),
    _cron("cron_session_gc", "Delete expired sessions", "sys.session", "_gc", 1, "days"),
    _cron("cron_token_gc", "Delete expired account tokens", "auth.token", "_gc", 1, "hours"),
    _cron("cron_throttle_gc", "Forget old sign-in failures", "auth.throttle", "_gc", 1, "hours"),
    _cron("cron_job_gc", "Delete finished jobs", "sys.job", "_gc", 1, "days"),
    _cron("cron_audit_gc", "Delete old audit events", "sys.audit", "_gc", 1, "days"),
    _cron("cron_error_gc", "Delete old errors", "sys.error", "_gc", 1, "days"),
    _cron("cron_event_gc", "Delete sent events", "sys.event", "_gc", 1, "days"),
    _cron("cron_automation_time", "Run time-based automation rules", "sys.automation_rule",
          "_run_time_rules", 5, "minutes"),
    _cron("cron_automation_run_gc", "Delete old automation runs", "sys.automation_run", "_gc",
          1, "days"),
    _cron("cron_webhook_delivery_gc", "Delete old webhook deliveries", "sys.webhook.delivery",
          "_gc", 1, "days"),
    _cron("cron_attachment_gc", "Delete unreferenced files", "sys.attachment",
          "_gc_file_store", 1, "days"),
    _cron("cron_transient_vacuum", "Delete old wizard records", "sys.model",
          "_vacuum_transients", 1, "hours"),
]  # fmt: skip
