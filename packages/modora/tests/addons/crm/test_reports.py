# SPDX-License-Identifier: Apache-2.0
# pyright: reportOptionalMemberAccess=false
"""P14.9, P14.10: targets, the forecast against last week's, and the reports, each one query
and equal to what is counted by hand on the demo data."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

import pytest

from modora.exceptions import UserError, ValidationError
from modora.orm import Environment, fields
from modora.tests import assert_query_count

TODAY = fields.Date.today()


def month(ahead: int = 0, day: int = 1) -> date:
    months = TODAY.year * 12 + TODAY.month - 1 + ahead
    return date(months // 12, months % 12 + 1, day)


def make(env, **values):
    return env["crm.deal"].create({"name": "Deal", **values})


def total(env, domain=(), *names, model="crm.forecast"):
    (row,) = env[model].read_group(list(domain), [], [f"{name}:sum" for name in names])
    return [round(row[f"{name}:sum"] or 0, 2) for name in names]


# ---------------------------------------------------------------- targets
def test_targets_are_shared_out_over_months(env, people):
    target = env["crm.target"].create({"user_id": people.own.id, "period": "quarter",
                                       "date_start": date(2027, 5, 20), "amount": 1000})  # fmt: skip
    assert target.date_start == date(2027, 4, 1)
    assert [(m.date.month, m.amount) for m in target.month_ids] == [
        (4, 333.34), (5, 333.33), (6, 333.33)]  # fmt: skip
    target.write({"period": "year", "amount": 1200})
    assert target.date_start == date(2027, 1, 1)
    assert target.month_ids.mapped("amount") == [100] * 12
    with pytest.raises(ValidationError, match="another target for 2027-03"):
        env["crm.target"].create({"user_id": people.own.id, "date_start": date(2027, 3, 1),
                                  "amount": 5})  # fmt: skip


def test_a_team_has_its_own_target(env, people):
    env["crm.target"].create([
        {"team_id": people.team.id, "date_start": month(), "amount": 500},
        {"team_id": people.team.id, "user_id": people.own.id, "date_start": month(), "amount": 300},
    ])  # fmt: skip
    assert total(env, [], "target", "team_target") == [300, 500]
    with pytest.raises(ValidationError, match="somebody's or a team's"), env.cr.savepoint():
        env["crm.target"].create({"date_start": month(), "amount": 1})
        env.flush_all()


# ---------------------------------------------------------------- forecast
def test_the_measures_go_from_sure_to_hopeful(env, stages, people):
    for amount, category in ((100, "pipeline"), (200, "best"), (400, "commit")):
        make(env, amount=amount, expected_close=month(1), forecast_category=category,
             probability=50)  # fmt: skip
    make(env, amount=800, expected_close=month(3), stage_id=stages.new.id)._close("won")
    make(env, amount=5000, expected_close=month(1))._close("lost")
    make(env, amount=9000)  # nobody knows when
    names = ("closed", "commit", "best", "value", "weighted")
    assert total(env, [], *names) == [800, 1200, 1400, 1500, 1150]
    # a won deal counts in the month it was won in
    assert total(env, [("date", "<", month(1))], *names) == [800] * 5
    with assert_query_count(env, 1):
        rows = env["crm.forecast"].read_group([], ["date:month"], [f"{n}:sum" for n in names])
    assert [row["date:month"] for row in rows] == [month(), month(1)]
    with pytest.raises(UserError, match="cannot be changed"):
        env["crm.forecast"].create({})


def test_a_deal_counts_on_the_day_of_its_owner(env, people):
    """Closed at 01:00 on 1 January in Riyadh: in January, whoever closes it."""
    owner = env.user
    for tz, day in (("Asia/Riyadh", date(2026, 1, 1)), ("America/New_York", date(2025, 12, 31))):
        owner.tz = tz
        won = env.ref("crm.stage_won").id
        deal = make(env, amount=100, user_id=owner.id, stage_id=won,
                    date_closed="2025-12-31 22:00:00")  # fmt: skip
        assert deal.forecast_date == day


def test_the_forecast_beside_the_one_of_a_week_ago(env, stages, people):
    one, two = make(env, amount=100, expected_close=month(1)), make(
        env, amount=1000, expected_close=month(1), forecast_category="commit")  # fmt: skip
    old = make(env, amount=7, expected_close=month(-12))
    snapshots = env["crm.forecast_snapshot"]
    assert snapshots._cron_take(TODAY - timedelta(days=14)) == 2
    one.amount = 300
    assert snapshots._cron_take(TODAY - timedelta(days=7)) == 2
    assert snapshots._cron_take(TODAY - timedelta(days=7)) == 2  # again: replaced
    two.expected_close = month(2)
    one.amount = 500
    snapshots._cron_take(TODAY)  # today's is not a week ago's
    assert snapshots.search_count([]) == 6
    assert total(env, [("date", "=", month(1))], "value", "last_commit") == [500, 1000]
    last = one.probability * 3 + two.probability * 10
    assert total(env, [], "last_weighted") == [last]
    assert old.forecast_date == month(-12)
    rows = env["crm.forecast"].search_read([("last_commit", ">", 0)], ["last_commit", "date"])
    assert [(row["last_commit"], row["date"]) for row in rows] == [(1000, month(1))]


def test_people_see_the_forecast_of_their_deals(env, people):
    for user, amount in ((people.own, 10), (people.mate, 200), (people.manager, 3000)):
        make(env, amount=amount, expected_close=month(), user_id=user.id,
             team_id=people.team.id if user != people.manager else False)  # fmt: skip
        env["crm.target"].create({"user_id": user.id, "date_start": month(), "amount": amount * 2,
                                  "team_id": people.team.id if user != people.manager else False})  # fmt: skip
    env.flush_all()
    for user, amount in ((people.own, 10), (people.lead, 210), (people.all, 3210)):
        for model in ("crm.forecast",):
            seen = total(env(user=user.id, su=False), [], "value", "target", model=model)
            assert seen == [amount, amount * 2], user.login


def test_from_this_quarter_on(env):
    forecast = env["crm.forecast"]
    make(env, amount=1, expected_close=month(-7))
    make(env, amount=2, expected_close=month(4))
    assert total(env, [("is_current", "=", True)], "value") == [2]
    assert [row.is_current for row in forecast.search([])] == [False, True]


# ---------------------------------------------------------------- reports
def test_how_far_deals_get(env, stages, pipeline):
    jumped, stuck, won, back = (make(env, amount=10) for _ in range(4))
    jumped.stage_id = stages.negotiation  # past two stages
    jumped._close("lost")
    won.stage_id = stages.qualified
    won._close("won")
    back.stage_id = stages.proposal
    back.stage_id = stages.new
    rows = env["crm.funnel"].read_group([], ["stage_id"], ["__count", "conversion:avg"])
    found = {row["stage_id"]: (row["__count"], row["conversion:avg"]) for row in rows}
    assert found == {
        stages.new.id: (4, 100), stages.qualified.id: (3, 100),
        stages.proposal.id: (3, 100),  # "back" got here and is open: it does not count yet
        stages.negotiation.id: (2, 50), stages.won.id: (1, None),
    }  # fmt: skip
    assert stuck.kind == "open"
    # somewhere else a deal starts anew, and archived ones do not count
    other = env["crm.pipeline"].create({"name": "Other"})
    back.write({"stage_id": other._stage().id})
    assert back.reached_stage_id == other._stage()
    back._close("lost")
    back.stage_id = stages.lost
    assert not back.reached_stage_id
    stuck.active = False
    rows = env["crm.funnel"].read_group([], ["stage_id"], ["__count"])
    assert {row["stage_id"]: row["__count"] for row in rows} == {
        stages.new.id: 2, stages.qualified.id: 2, stages.proposal.id: 2,
        stages.negotiation.id: 2, stages.won.id: 1,
    }  # fmt: skip
    groups = env["crm.funnel"].read_group_spec([], ["stage_id"], ["__count"])["groups"]
    ordered = sorted(groups, key=lambda g: g["stage_id"]["place"])
    assert ordered[0]["stage_id"]["id"] == stages.new.id
    assert ordered[-1]["stage_id"]["id"] == stages.won.id


@pytest.fixture(scope="module")
def demo(install_modules):
    with install_modules("crm", with_demo=True) as registry, registry.cursor() as cr:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)


def by(env, model, group, *aggregates, domain=()):
    with assert_query_count(env, 1):
        rows = env[model].read_group(list(domain), [group], list(aggregates))
    return {row[group]: tuple(round(row[a] or 0, 1) for a in aggregates) for row in rows}


def test_the_reports_match_the_deals_of_the_demo(demo):
    env = demo
    env.flush_all()
    deals = env["crm.deal"].search([])
    closed = deals.filtered(lambda d: d.kind != "open")
    assert len(deals) > 20 and len(closed) > 10

    for group in ("source_id", "user_id", "close_reason_id"):
        won, lost = defaultdict(int), defaultdict(int)
        for deal in closed:
            (won if deal.kind == "won" else lost)[deal[group].id or None] += 1
        expected = {key: (round(100 * won[key] / (won[key] + lost[key]), 1), won[key] + lost[key])
                    for key in {*won, *lost}}  # fmt: skip
        assert by(env, "crm.win_rate", group, "rate:avg", "__count") == expected

    labels: dict[int, list[int]] = defaultdict(list)
    for deal in closed:
        for label in deal.label_ids:
            labels[label.id].append(100 if deal.kind == "won" else 0)
    assert by(env, "crm.label_win_rate", "label_id", "rate:avg") == {
        key: (round(sum(all_) / len(all_), 1),) for key, all_ in labels.items()
    }

    stays: dict[int, list[float]] = defaultdict(list)
    for change in env["crm.deal.stage_change"].search([("from_stage_id", "!=", False)]):
        stays[change.from_stage_id.id].append(change.days)
    assert by(env, "crm.stage_time", "stage_id", "days:avg", "__count") == {
        key: (pytest.approx(sum(all_) / len(all_), abs=0.1), len(all_))
        for key, all_ in stays.items()
    }

    stages = env.ref("crm.pipeline_sales").stage_ids.filtered(lambda s: s.kind != "lost")
    order = stages.sorted(lambda s: (s.kind == "won", s.sequence)).ids
    reached: dict[int, list[Any]] = defaultdict(list)
    for deal in deals:
        entered = [order.index(c.to_stage_id.id) for c in deal.change_ids
                   if c.to_stage_id.id in order]  # fmt: skip
        for place in range(max(entered) + 1):
            left = max(entered) > place
            reached[order[place]].append(100 if left else None if deal.kind == "open" else 0)
    expected = {}
    for key, all_ in reached.items():
        decided = [] if key == order[-1] else [one for one in all_ if one is not None]
        rate = round(sum(decided) / len(decided), 1) if decided else 0
        expected[key] = (len(all_), rate)
    assert by(env, "crm.funnel", "stage_id", "__count", "conversion:avg") == expected

    counted = deals.filtered("forecast_date")
    months: dict[date, float] = defaultdict(float)
    for deal in counted:
        months[deal.forecast_date.replace(day=1)] += deal.weighted_value
    found = by(env, "crm.forecast", "date:month", "weighted:sum", domain=[("deal_id", "!=", False)])
    assert found == {key: (round(value, 1),) for key, value in months.items()}


def test_the_dashboard_reads_each_number_with_one_query(demo):
    env = demo
    env.flush_all()
    arch = env["sys.view"].sudo().search([("model", "=", "crm.deal"), ("type", "=", "dashboard")])
    assert len(arch) == 1
    assert env.ref("crm.menu_dashboard").sequence < env.ref("crm.menu_my_deals").sequence
    now = fields.Datetime.now()
    assert isinstance(now, datetime)
    for model in ("crm.forecast", "crm.funnel", "crm.stage_time", "crm.win_rate"):
        with assert_query_count(env, 1):
            assert env[model].search_count([]) > 0
