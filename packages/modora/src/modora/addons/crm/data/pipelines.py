# SPDX-License-Identifier: Apache-2.0
"""A first pipeline and the usual reasons (loaded on install only: people adapt them)."""

from modora.data import record, ref

NOUPDATE = True

RECORDS = [
    record("pipeline_sales", "crm.pipeline", name="Sales", sequence=10, company_id=False,
           stage_ids=[]),
    record("stage_new", "crm.pipeline.stage", name="New", pipeline_id=ref("pipeline_sales"),
           sequence=10, probability=10, forecast_category="pipeline", stale_days=7),
    record("stage_qualified", "crm.pipeline.stage", name="Qualified",
           pipeline_id=ref("pipeline_sales"), sequence=20, probability=25,
           forecast_category="pipeline", stale_days=14),
    record("stage_proposal", "crm.pipeline.stage", name="Proposal",
           pipeline_id=ref("pipeline_sales"), sequence=30, probability=50,
           forecast_category="best", stale_days=14),
    record("stage_negotiation", "crm.pipeline.stage", name="Negotiation",
           pipeline_id=ref("pipeline_sales"), sequence=40, probability=75,
           forecast_category="commit", stale_days=21),
    record("stage_won", "crm.pipeline.stage", name="Won", pipeline_id=ref("pipeline_sales"),
           sequence=50, kind="won"),
    record("stage_lost", "crm.pipeline.stage", name="Lost", pipeline_id=ref("pipeline_sales"),
           sequence=60, kind="lost"),
    record("reason_fit", "crm.close_reason", name="Best fit", outcome="won", sequence=10),
    record("reason_price_won", "crm.close_reason", name="Price", outcome="won", sequence=20),
    record("reason_relation", "crm.close_reason", name="Existing customer", outcome="won",
           sequence=30),
    record("reason_price", "crm.close_reason", name="Too expensive", sequence=10),
    record("reason_competitor", "crm.close_reason", name="Chose another supplier", sequence=20),
    record("reason_budget", "crm.close_reason", name="No budget", sequence=30),
    record("reason_silence", "crm.close_reason", name="No answer", sequence=40),
    record("reason_no_fit", "crm.close_reason", name="Not what they need", sequence=50),
]  # fmt: skip
