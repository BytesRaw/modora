# SPDX-License-Identifier: Apache-2.0
"""What the CRM does by itself (loaded on install only: administrators adapt it)."""

from datetime import datetime, time, timedelta

from modora.data import Command, record

NOUPDATE = True
_today = datetime.now().date()
MONDAY = datetime.combine(_today + timedelta(days=7 - _today.weekday()), time(0, 10))

RECORDS = [
    # deals that come in ask for the rules at once; this is for those made free since
    record("cron_assign", "sys.cron", name="Assign the deals nobody owns", model="crm.deal",
           method="_cron_assign", interval_number=15, interval_type="minutes"),
    record("cron_learn", "sys.cron", name="Learn from closed deals and score the open ones",
           model="crm.score_model", method="_cron_learn", interval_number=1,
           interval_type="days"),
    record("cron_forecast", "sys.cron", name="Keep the forecast of the week",
           model="crm.forecast_snapshot", method="_cron_take", interval_number=1,
           interval_type="weeks", nextcall=MONDAY),
    record("automation_late_answer", "sys.automation_rule", name="Tell when an answer is late",
           model="crm.deal", trigger="time", date_field="response_due", offset=0,
           offset_unit="minutes", domain=[["responded_at", "=", False], ["kind", "=", "open"]],
           action_ids=[Command.create({"kind": "call_method", "method": "tell_answer_is_late"})]),
]  # fmt: skip
