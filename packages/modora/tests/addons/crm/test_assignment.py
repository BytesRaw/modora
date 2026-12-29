# SPDX-License-Identifier: Apache-2.0
# pyright: reportOptionalMemberAccess=false
"""P14.6: who gets the deals that come in, and when they have to be answered."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta

import pytest

from modora.exceptions import AccessError, ValidationError
from modora.orm import Command, fields
from modora.tests import run_jobs


@pytest.fixture
def team(env, people):
    """Two who share the work, one of them half."""
    return env["org.team"].create({"name": "Inside sales", "leader_id": people.lead.id,
        "member_ids": [Command.create({"user_id": people.own.id}),
                       Command.create({"user_id": people.mate.id, "capacity": 0.5})]})  # fmt: skip


@pytest.fixture
def rule(env, team):
    return env["crm.assignment_rule"].create({"name": "All", "team_id": team.id})


def free(env, count: int, **values):
    return env["crm.deal"].create(
        [{"name": f"Free {i}", "user_id": False, "team_id": False, **values} for i in range(count)]
    )


def spread(deals) -> dict[str, int]:
    return dict(Counter(deal.user_id.login or "nobody" for deal in deals))


def test_by_turns_in_proportion_to_the_capacities(env, rule, team):
    first = free(env, 7)
    assert env["crm.assignment_rule"]._run() == 7
    second = free(env, 2)
    env["crm.assignment_rule"]._run()
    assert spread(first | second) == {"own": 6, "mate": 3}  # over the runs, not in each
    assert set(first.mapped("team_id").ids) == {team.id}
    assert first[0].assignment_rule_id == rule and first[0].date_assigned
    assert rule.deal_count == 9
    first[0].user_id = team.member_ids[1].user_id  # by hand
    assert not first[0].assignment_rule_id


def test_a_new_member_does_not_catch_up(env, rule, team, people):
    free(env, 300)
    env["crm.assignment_rule"]._run()
    team.write({"member_ids": [Command.create({"user_id": people.all.id})]})
    later = free(env, 25)
    env["crm.assignment_rule"]._run()
    assert spread(later) == {"own": 10, "mate": 5, "all": 10}


def test_by_load_up_to_a_limit(env, rule, people):
    rule.write({"method": "load", "max_open": 5})
    free(env, 4, user_id=people.own.id)
    deals = free(env, 7)
    other = env["crm.assignment_rule"].create({
        "name": "The rest", "sequence": 20, "max_open": 1, "team_id": env["org.team"].create({
            "name": "Overflow", "member_ids": [Command.create({"user_id": people.all.id})],
        }).id,
    })  # fmt: skip
    env["crm.assignment_rule"]._run()
    # mate has 0.5 of a share: three deals are as much as six
    assert spread(deals) == {"own": 1, "mate": 5, "all": 1}
    assert deals.filtered(lambda d: d.user_id == people.all).assignment_rule_id == other


def test_the_first_rule_that_matches(env, rule, people):
    big = env["crm.assignment_rule"].create({
        "name": "Big", "sequence": 1, "domain": "[('value', '>', 1000)]",
        "team_id": env["org.team"].create({
            "name": "Key accounts", "member_ids": [Command.create({"user_id": people.all.id})],
        }).id,
    })  # fmt: skip
    large, small = free(env, 1, amount=5000), free(env, 1, amount=10)
    owned = env["crm.deal"].create({"name": "Mine", "user_id": people.own.id, "amount": 9000})
    env["crm.assignment_rule"]._run()
    assert large.assignment_rule_id == big and small.assignment_rule_id != big
    assert owned.user_id == people.own and not owned.assignment_rule_id
    with pytest.raises(ValidationError, match="not a domain"):
        big.domain = "[('no_such_field', '=', 1)]"


def test_assigning_takes_as_many_queries_for_many_as_for_few(env, rule):
    counts = []
    for size in (6, 600):
        free(env, size)
        env.flush_all()
        env.invalidate_all()
        start = env.cr.query_count
        assert env["crm.assignment_rule"]._run() == size
        env.flush_all()
        counts.append(env.cr.query_count - start)
    assert counts[1] <= counts[0] + 4, counts


def test_sharing_out_rests_without_a_rule(env, rule):
    """P25.3"""
    crons = env["sys.cron"]
    crons.search([("method", "!=", "_cron_assign")]).write({"active": False})
    cron = crons.search([("method", "=", "_cron_assign")])
    assert cron.nextcall <= fields.Datetime.now()  # the rule woke it
    rule.active = False
    assert crons._schedule_due() == 0
    assert cron.nextcall > fields.Datetime.now() + timedelta(minutes=50)
    rule.active = True
    # also when the clock moves on while it is asked
    assert crons._schedule_due(cron.nextcall) == 1


def test_the_button_assigns_what_the_user_may_change(env, rule, people):
    deals = free(env, 3)
    deals[:2].with_user(people.all).action_assign()
    assert spread(deals) == {"own": 2, "nobody": 1}
    with pytest.raises(AccessError):
        deals[2].with_user(people.own).action_assign()


def test_who_comes_in_is_assigned_at_once(env, rule):
    deals = (
        env["crm.deal"]
        ._capture([{"email": f"p{i}@x.example"} for i in range(3)], "api")
        .mapped("deal_id")
    )
    assert len(env["sys.job"].search([("method", "=", "_cron_assign"), ("state", "=", "pending")])) == 1  # fmt: skip
    run_jobs(env)
    env.invalidate_all()
    assert "nobody" not in spread(deals)


# ---------------------------------------------------------------- answers
def test_the_deadline_is_in_working_hours(env, team):
    team.response_hours = 4
    team.schedule_id = env.ref("base.schedule_standard")
    deal = free(env, 1)
    friday = datetime(2026, 12, 18, 16, 0)
    deal._put({"date_inquiry": friday, "team_id": team.id})
    assert deal.response_due == team._schedule().add_hours(friday, 4)
    assert deal.response_due.weekday() == 0  # Monday
    assert not free(env, 1, team_id=team.id).response_due  # made by a colleague


def test_the_first_answer_counts(env, team, people):
    team.response_hours = 1
    deals = env["crm.deal"]
    entries = [{"email": f"a{i}@x.example", "values": {"team_id": team.id},
                "user_id": people.own.id} for i in range(4)]  # fmt: skip
    late, called, noted, written = deals._capture(entries, "api").mapped("deal_id")
    (late | called | noted | written)._put({"date_inquiry": fields.Datetime.now() - timedelta(days=9)})  # fmt: skip
    everybody = late | called | noted | written
    assert deals.search([("is_response_late", "=", True)]) == everybody.sorted("id", reverse=True)
    written.with_user(people.own).message_post("Hello, thank you.")
    noted.with_user(people.own).message_post("Rings a bell", message_type="note")
    ids = called.with_user(people.own).activity_schedule("Call", kind="mail.kind_call")
    todo = late.with_user(people.own).activity_schedule("Look it up", kind="mail.kind_todo")
    env["mail.activity"].with_user(people.own).browse(ids + todo).action_done()
    env.invalidate_all()
    assert everybody.mapped("is_response_late") == [True, False, True, False]
    assert written.responded_at and called.responded_at and called.response_time > 1
    first = written.responded_at
    written.with_user(people.own).message_post("And another thing.")
    assert written.responded_at == first


def test_owners_and_leaders_hear_of_late_answers(env, team, people):
    team.response_hours = 1
    deal = env["crm.deal"]._capture([{"email": "late@x.example", "values": {"team_id": team.id},
                                      "user_id": people.own.id}], "api").deal_id  # fmt: skip
    deal._put({"date_inquiry": fields.Datetime.now() - timedelta(days=9)})
    rule = env.ref("crm.automation_late_answer")
    rule.last_check = fields.Datetime.now() - timedelta(days=30)
    rule._run_time_rules()
    run_jobs(env)
    told = env["mail.inbox"].search([("res_id", "=", deal.id), ("res_model", "=", "crm.deal"),
                                     ("kind", "=", "activity")])  # fmt: skip
    assert told.mapped("user_id") == people.own | people.lead
