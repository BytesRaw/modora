# SPDX-License-Identifier: Apache-2.0
"""P11.15: teams, working schedules and business time through the models."""

from __future__ import annotations

from datetime import datetime

import pytest

from modora.data import Command
from modora.exceptions import UserError, ValidationError


def test_standard_schedule(env):
    standard = env.ref("base.schedule_standard")
    assert standard.weekly_hours == 40
    assert env["org.schedule"]._default_schedule() == standard
    # Monday 2026-03-23 16:00 UTC + 2 h = Tuesday 09:00
    assert standard.add_hours("2026-03-23 16:00:00", 2) == datetime(2026, 3, 24, 9)
    assert standard.hours_between("2026-03-20 16:00:00", "2026-03-23 09:00:00") == 2


def test_schedule_with_holidays_and_time_zone(env):
    schedule = env["org.schedule"].create({
        "name": "Berlin", "tz": "Europe/Berlin",
        "hours_ids": [Command.create({"weekday": str(d), "hour_from": 9, "hour_to": 17})
                      for d in range(5)],
        "holiday_ids": [Command.create({"name": "Easter", "date_from": "2026-04-03",
                                        "date_to": "2026-04-06"})],
    })  # fmt: skip
    assert schedule.weekly_hours == 40
    # Thursday 2026-04-02 16:00 CEST + 2 h: Friday and Monday are holidays → Tue 10:00 CEST
    assert schedule.add_hours(datetime(2026, 4, 2, 14), 2) == datetime(2026, 4, 7, 8)
    company = env.ref("base.main_company")
    company.schedule_id = schedule
    assert env["org.schedule"].with_company(company)._default_schedule() == schedule
    with pytest.raises(ValidationError, match="timezone"), env.cr.savepoint():
        schedule.tz = "Mars/Olympus"
    with pytest.raises(ValidationError, match="0 to 24"), env.cr.savepoint():
        schedule.hours_ids[0].hour_to = 25
    with pytest.raises(UserError, match="date and time"):
        schedule.add_hours("", 1)


def test_teams(env):
    admin, demo = env.ref("base.user_admin"), env.ref("base.user_demo")
    team = env["org.team"].create({
        "name": "Sales", "leader_id": admin.id,
        "member_ids": [Command.create({"user_id": admin.id, "role": "lead"}),
                       Command.create({"user_id": demo.id, "capacity": 0.5})],
    })  # fmt: skip
    assert team.member_count == 2
    assert team.company_id == env.company
    assert team._assignable_members().mapped("user_id") == admin | demo
    team.member_ids.filtered(lambda m: m.user_id == demo).active_assignment = False
    assert team._assignable_members().mapped("user_id") == admin
    assert team._schedule() == env.ref("base.schedule_standard")
    with pytest.raises(ValidationError, match="already a member"), env.cr.savepoint():
        team.write({"member_ids": [Command.create({"user_id": admin.id})]})
        env.flush_all()


def test_members_read_teams(env):
    demo = env.ref("base.user_demo")
    env["org.team"].create({"name": "Support"})
    assert env["org.team"].with_user(demo).search_count([("name", "=", "Support")]) == 1
