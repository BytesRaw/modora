# SPDX-License-Identifier: Apache-2.0
"""P11.12: automation rules: event, time and webhook triggers, conditions, actions, the run log
and the loop guard."""

from __future__ import annotations

import textwrap
from datetime import timedelta
from pathlib import Path

import pytest

import modora.addons
from modora.data import Command
from modora.exceptions import ValidationError
from modora.modules.discovery import forget_addons
from modora.orm import Environment, fields
from modora.orm import events as ev
from modora.tests import assert_query_count, run_jobs

ADDON = {
    "__manifest__.py": """\
        {"name": "Automation test", "version": "0.1.0", "depends": ["mail"],
         "data": ["security/sys.access.csv"]}
    """,
    "__init__.py": "from . import models\n",
    "models.py": """\
        from modora import api, fields, models


        class Lead(models.Model):
            _name = "auto.lead"
            _inherit = ["mail.thread"]
            _description = "Lead"

            name = fields.Char(required=True)
            stage = fields.Selection([("new", "New"), ("open", "Open"), ("won", "Won")],
                                     default="new")
            priority = fields.Integer()
            note = fields.Char()
            due = fields.Datetime()
            touched = fields.Integer()

            @api.automatable
            def touch(self):
                for lead in self:
                    lead.touched += 1

            def not_allowed(self):
                return True
    """,
    "security/sys.access.csv": """\
        id,name,model,group_id,operations,domain
        access_lead_user,Leads,auto.lead,base.group_user,crud,
    """,
}


@pytest.fixture(scope="module")
def addons(tmp_path_factory):
    folder: Path = tmp_path_factory.mktemp("automation_addons")
    for relative, content in ADDON.items():
        target = folder / "autotest" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(textwrap.dedent(content), encoding="utf-8")
    path = list(modora.addons.__path__)
    yield folder
    modora.addons.__path__[:] = path  # type: ignore[index]
    forget_addons(["autotest"])


@pytest.fixture(scope="module")
def registry(install_modules, addons):
    with install_modules("autotest", addons_path=[addons]) as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {}, su=True)
    finally:
        cr.close()
        with registry.cursor() as own:  # drop the subscriptions a test left in the registry
            ev.reload(registry, own)


def _rule(env, actions, **values):
    return env["sys.automation_rule"].create({
        "name": values.pop("name", "Rule"), "model": "auto.lead",
        "action_ids": [Command.create(action) for action in actions], **values,
    })  # fmt: skip


def _runs(rule):
    rule.invalidate_recordset()
    return [(run.state, run.record_count) for run in rule.run_ids.sorted("id")]


def test_event_rule_with_a_condition(env):
    rule = _rule(env, [{"kind": "set_values", "values": {"note": "triaged", "priority": 2}}],
                 trigger="create", domain=[["stage", "=", "new"]])  # fmt: skip
    assert env.registry.event_interest["auto.lead"].create
    leads = env["auto.lead"].create([{"name": "A"}, {"name": "B"}, {"name": "C", "stage": "open"}])
    run_jobs(env)
    assert leads.mapped("note") == ["triaged", "triaged", None]
    assert leads.mapped("priority") == [2, 2, 0]
    assert _runs(rule) == [("done", 2)]


def test_changed_fields_and_method_actions(env):
    rule = _rule(env, [{"kind": "call_method", "method": "touch"}],
                 trigger="write", write_fields="stage")  # fmt: skip
    lead = env["auto.lead"].create({"name": "Write"})
    lead.write({"note": "not watched"})
    run_jobs(env)
    assert lead.touched == 0
    lead.write({"stage": "open"})
    run_jobs(env)
    assert lead.touched == 1 and _runs(rule) == [("done", 1)]


def test_loop_guard_stops_a_rule_triggering_itself(env):
    rule = _rule(env, [{"kind": "set_values", "values": {"priority": 5}}],
                 trigger="write", name="Self")  # fmt: skip
    lead = env["auto.lead"].create({"name": "Loop"})
    lead.write({"note": "go"})
    ran = run_jobs(env)
    assert ran < 10  # no endless chain of jobs
    assert lead.priority == 5
    assert _runs(rule) == [("done", 1), ("guarded", 1)]
    assert "loop guard" in rule.run_ids.filtered(lambda r: r.state == "guarded").error


def test_loop_guard_across_rules(env):
    first = _rule(env, [{"kind": "set_values", "values": {"priority": 1}}],
                  trigger="write", write_fields="note", name="Note sets priority")  # fmt: skip
    second = _rule(env, [{"kind": "set_values", "values": {"note": "again"}}],
                   trigger="write", write_fields="priority", name="Priority sets note")  # fmt: skip
    lead = env["auto.lead"].create({"name": "Ping-pong"})
    lead.write({"note": "start"})
    run_jobs(env)
    assert (lead.note, lead.priority) == ("again", 1)
    assert _runs(first) == [("done", 1), ("guarded", 1)]  # second caused it, first is in the chain
    assert _runs(second) == [("done", 1)]
    guarded = first.run_ids.filtered(lambda r: r.state == "guarded")
    assert guarded.chain == [first.id, second.id]


def test_time_rule_over_10000_records_runs_in_batches(env):
    now = fields.Datetime.now()
    rule = _rule(env, [{"kind": "set_values", "values": {"stage": "open"}}],
                 trigger="time", date_field="due", offset=-1, offset_unit="hours",
                 domain=[["stage", "=", "new"]], batch_size=1000)  # fmt: skip
    rule.last_check = now - timedelta(hours=1)  # checked an hour ago: due within the hour
    soon = now + timedelta(minutes=30)  # one hour before it is now past
    later = now + timedelta(hours=3)  # not yet
    leads = env["auto.lead"].create(
        [{"name": f"T{i}", "due": soon if i < 10_000 else later} for i in range(10_050)]
    )
    env.flush_all()
    # the rules, one search of the records, one job per batch of 1,000, the check time
    with assert_query_count(env, 6 + 10, exact=False):
        queued = env["sys.automation_rule"]._run_time_rules()
    assert queued == 10
    assert rule.last_check >= now
    run_jobs(env, limit=50)
    assert _runs(rule) == [("done", 1000)] * 10
    stages = leads.mapped("stage")
    assert stages.count("open") == 10_000 and stages.count("new") == 50
    # checked again: nothing new in the window
    assert env["sys.automation_rule"]._run_time_rules() == 0


def test_time_rule_batches_cost_constant_queries(env):
    rule = _rule(env, [{"kind": "set_values", "values": {"note": "late"}}], trigger="time",
                 date_field="due", offset=1, offset_unit="days")  # fmt: skip
    yesterday = fields.Datetime.now() - timedelta(days=1, minutes=1)
    small = env["auto.lead"].create([{"name": f"S{i}", "due": yesterday} for i in range(10)])
    large = env["auto.lead"].create([{"name": f"L{i}", "due": yesterday} for i in range(500)])
    env.flush_all()
    counts = []
    for leads in (small, large):
        with assert_query_count(env, 20, exact=False):
            start = env.cr.query_count
            rule._run(leads.ids)
            env.flush_all()
            counts.append(env.cr.query_count - start)
    assert counts[0] == counts[1]
    assert set(small.mapped("note")) == {"late"}


def test_mail_actions(env):
    kind = env["mail.activity.kind"].create({"name": "Call", "summary": "Call the lead"})
    rule = _rule(env, [
        {"kind": "message", "body": "Welcome aboard", "message_type": "note"},
        {"kind": "activity", "activity_kind_id": kind.id, "activity_days": 2},
    ], trigger="create")  # fmt: skip
    lead = env["auto.lead"].create({"name": "Mailed"})
    run_jobs(env)
    assert _runs(rule) == [("done", 1)]
    messages = env["mail.message"].search(
        [("res_model", "=", "auto.lead"), ("res_id", "=", lead.id)]
    )
    assert "Welcome aboard" in " ".join(messages.mapped("body"))
    activity = env["mail.activity"].search([("res_model", "=", "auto.lead"),
                                            ("res_id", "=", lead.id)])  # fmt: skip
    assert activity.summary == "Call the lead"
    assert activity.date_deadline == fields.Date.today() + timedelta(days=2)


def test_webhook_action_and_failure_log(env):
    hook = env["sys.webhook"].create(
        {"name": "Out", "url": "http://127.0.0.1:9/", "model": "auto.lead"}
    )
    rule = _rule(env, [{"kind": "webhook", "webhook_id": hook.id}], trigger="create")
    lead = env["auto.lead"].create({"name": "Sent"})
    run_jobs(env)
    [event] = hook.delivery_ids.events
    assert (event["event"], event["record_id"], event["rule"]) == ("automation", lead.id, "Rule")
    # an action that fails is logged and rolled back, the others' records stay as they were
    broken = _rule(env, [
        {"kind": "set_values", "values": {"note": "first"}},
        {"kind": "set_values", "values": {"name": False}},  # required
    ], trigger="create", name="Broken")  # fmt: skip
    other = env["auto.lead"].create({"name": "Unlucky"})
    run_jobs(env)
    assert broken.run_ids.state == "failed" and broken.run_ids.error
    assert other.note is None
    assert _runs(rule)[-1] == ("done", 1)


def test_checks(env):
    for actions, values, message in [
        ([], {"trigger": "write", "write_fields": "nope"}, "not found"),
        ([], {"trigger": "time", "date_field": "name"}, "Date or Datetime"),
        ([], {"trigger": "event"}, "event's name"),
        ([], {"domain": [["nope", "=", 1]]}, "not a valid domain"),
        ([{"kind": "call_method", "method": "not_allowed"}], {}, "automatable"),
        ([{"kind": "set_values", "values": {"nope": 1}}], {}, "no field"),
        ([{"kind": "message"}], {}, "message to post"),
    ]:
        with pytest.raises(ValidationError, match=message), env.cr.savepoint():
            _rule(env, actions, **values)


def test_custom_event_trigger(env):
    rule = _rule(env, [{"kind": "call_method", "method": "touch"}], trigger="event",
                 event_name="escalate")  # fmt: skip
    lead = env["auto.lead"].create({"name": "Escalated"})
    assert env["sys.event"].emit(lead, "escalate") is True
    run_jobs(env)
    assert lead.touched == 1 and _runs(rule) == [("done", 1)]
