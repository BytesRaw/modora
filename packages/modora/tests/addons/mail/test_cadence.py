# SPDX-License-Identifier: Apache-2.0
"""P11.2: activity kinds and cadences, started, advanced and stopped in batch."""

from __future__ import annotations

import textwrap
from datetime import timedelta
from pathlib import Path

import pytest

import modora.addons
from modora.addons.mail.models.activity_kind import deadline_after
from modora.data import Command
from modora.exceptions import UserError, ValidationError
from modora.modules.discovery import forget_addons
from modora.orm import Environment, fields
from modora.tests import assert_query_count

ADDON = {
    "__manifest__.py": """\
        {"name": "Cadence test", "version": "0.1.0", "depends": ["mail"],
         "data": ["security/sys.access.csv"]}
    """,
    "__init__.py": "from . import models\n",
    "models.py": """\
        from modora import fields, models


        class Lead(models.Model):
            _name = "cad.lead"
            _inherit = ["mail.thread"]
            _description = "Lead"

            name = fields.Char(required=True)
            stage = fields.Selection([("open", "Open"), ("won", "Won")], default="open")
            user_id = fields.Many2one("auth.user", string="Salesperson")
    """,
    "security/sys.access.csv": """\
        id,name,model,group_id,operations,domain
        access_lead_user,Leads,cad.lead,base.group_user,crud,
    """,
}


@pytest.fixture(scope="module")
def addons(tmp_path_factory):
    folder: Path = tmp_path_factory.mktemp("cadence_addons")
    for relative, content in ADDON.items():
        target = folder / "cadencetest" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(textwrap.dedent(content), encoding="utf-8")
    path = list(modora.addons.__path__)
    yield folder
    modora.addons.__path__[:] = path  # type: ignore[index]
    forget_addons(["cadencetest"])


@pytest.fixture(scope="module")
def registry(install_modules, addons):
    with install_modules("cadencetest", with_demo=True, addons_path=[addons]) as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.close()


@pytest.fixture
def cadence(env):
    """Call now (who started it), email after 2 days (the salesperson), meeting after
    3 business hours (the admin), while the lead is open."""
    admin = env.ref("base.user_admin")
    return env["mail.cadence"].create({
        "name": "New lead", "model": "cad.lead", "domain": "[('stage', '=', 'open')]",
        "step_ids": [
            Command.create({"sequence": 1, "kind_id": env.ref("mail.kind_call").id}),
            Command.create({"sequence": 2, "kind_id": env.ref("mail.kind_email").id,
                            "summary": "Send the brochure", "delay_count": 2,
                            "assignee": "field", "assignee_field": "user_id"}),
            Command.create({"sequence": 3, "kind_id": env.ref("mail.kind_meeting").id,
                            "delay_count": 3, "delay_unit": "business_hours",
                            "assignee": "user", "user_id": admin.id}),
        ],
    })  # fmt: skip


def _leads(env, count):
    demo = env.ref("base.user_demo")
    return env["cad.lead"].create([{"name": f"L{i}", "user_id": demo.id} for i in range(count)])


def _open(env, cadence, leads):
    return env["mail.activity"].search(
        [("cadence_id", "=", cadence.id), ("res_id", "in", leads.ids)]
    )


def test_kinds_and_activity_schedule(env):
    lead = _leads(env, 1)
    call = env.ref("mail.kind_call")
    assert call.next_kind_id == env.ref("mail.kind_follow_up")
    [activity_id] = lead.activity_schedule(kind="mail.kind_call")
    activity = env["mail.activity"].browse(activity_id)
    assert activity.summary == "Call" and activity.kind_id == call
    assert activity.date_deadline == fields.Date.today() + timedelta(days=1)
    [entry] = lead.message_fetch()["activities"]
    assert (entry["kind"], entry["category"], entry["icon"]) == ("Call", "call", "phone")
    with pytest.raises(UserError, match="summary or a kind"):
        lead.activity_schedule()


def test_business_hours_deadline(env):
    schedule = env.ref("base.schedule_standard")
    friday_4pm = fields.Datetime.to_datetime("2026-03-27 16:00:00")
    # one hour on Friday, two on Monday
    assert deadline_after(env, 3, "business_hours", friday_4pm).isoformat() == "2026-03-30"
    assert schedule.add_hours(friday_4pm, 3) == fields.Datetime.to_datetime("2026-03-30 10:00")
    assert deadline_after(env, 2, "days", friday_4pm).isoformat() == "2026-03-29"


def test_cadence_runs_through_its_steps(env, cadence):
    admin, demo = env.ref("base.user_admin"), env.ref("base.user_demo")
    leads = _leads(env, 4)
    leads[3].stage = "won"
    assert leads.with_user(admin).cadence_start(cadence.id) == 3  # the won lead does not match
    assert leads.cadence_start(cadence.id) == 0  # already in it
    first = _open(env, cadence, leads)
    assert sorted(first.mapped("res_id")) == leads[:3].ids
    assert set(first.mapped("user_id")) == {admin}  # who started it
    assert set(first.mapped("summary")) == {"Call"}

    first.action_done()
    second = _open(env, cadence, leads)
    assert set(second.mapped("summary")) == {"Send the brochure"}
    assert set(second.mapped("user_id")) == {demo}  # the salesperson
    assert set(second.mapped("date_deadline")) == {fields.Date.today() + timedelta(days=2)}

    leads[0].stage = "won"  # leaves the cadence when its step is done
    second.action_done()
    third = _open(env, cadence, leads)
    assert sorted(third.mapped("res_id")) == leads[1:3].ids
    assert set(third.mapped("user_id")) == {admin}  # the given user
    left = leads[0].message_fetch()["messages"]
    assert "no longer matches" in left[0]["body"]

    leads[1].stage = "won"  # leaves it at the hourly check
    assert env["mail.cadence"]._cron_check() == 1
    assert _open(env, cadence, leads).mapped("res_id") == [leads[2].id]

    _open(env, cadence, leads).action_done()
    assert not _open(env, cadence, leads)
    assert "Cadence finished: New lead" in leads[2].message_fetch()["messages"][0]["body"]


def test_stop(env, cadence):
    leads = _leads(env, 3)
    leads.cadence_start(cadence.id)
    assert leads[:2].cadence_stop() == 2
    assert _open(env, cadence, leads).mapped("res_id") == [leads[2].id]
    assert "Cadence stopped: New lead" in leads[0].message_fetch()["messages"][0]["body"]


def test_checks(env, cadence):
    with pytest.raises(ValidationError, match="user field"), env.cr.savepoint():
        cadence.step_ids[0].write({"assignee": "field", "assignee_field": "name"})
    with pytest.raises(ValidationError, match="no activities"), env.cr.savepoint():
        env["mail.cadence"].create({"name": "X", "model": "org.team"})
    with pytest.raises(ValidationError, match="invalid domain"), env.cr.savepoint():
        env["mail.cadence"].create({"name": "X", "model": "cad.lead", "domain": "[('x',"})
    empty = env["mail.cadence"].create({"name": "Empty", "model": "cad.lead"})
    with pytest.raises(UserError, match="has no steps"):
        _leads(env, 1).cadence_start(empty.id)
    with pytest.raises(UserError, match="not found"):
        _leads(env, 1).cadence_start("mail.no_such_cadence")


def _cycle_queries(env, cadence, count):
    """Queries to start the cadence on ``count`` leads, then to do each step in one call."""
    leads = _leads(env, count)
    env.flush_all()
    env.invalidate_all()
    leads = env["cad.lead"].browse(leads.ids)
    counts = []
    before = env.cr.query_count
    leads.cadence_start(cadence.id)
    env.flush_all()
    counts.append(env.cr.query_count - before)
    for _step in range(3):
        activities = _open(env, cadence, leads)
        assert len(activities) == count
        env.invalidate_all()
        activities = env["mail.activity"].browse(activities.ids)
        before = env.cr.query_count
        activities.action_done()
        env.flush_all()
        counts.append(env.cr.query_count - before)
    assert not _open(env, cadence, leads)
    return counts


def test_cadence_on_1000_records_in_batch(env, cadence):
    small = _cycle_queries(env, cadence, 10)
    with assert_query_count(env, sum(small) + 50, exact=False):  # the 1,000 below, at most
        large = _cycle_queries(env, cadence, 1000)
    assert large == small  # the same queries for 10 or 1,000 records
