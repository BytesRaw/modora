# SPDX-License-Identifier: Apache-2.0
"""Who may work in a company, and the companies of the demo data."""

from __future__ import annotations

import pytest

from modora.exceptions import ValidationError
from modora.orm import Command


def sent(env):
    """The channels told that the companies of their user changed, in this transaction."""
    pending = env.cr.precommit.data.get("sys.bus", [])
    return {m["channel"] for m in pending if m["message"]["type"] == "session/companies"}


def test_who_adds_a_company_works_in_it(env):
    admin, demo = env.ref("base.user_admin"), env.ref("base.user_demo")
    company = env["org.company"].with_user(admin).create({"name": "Pier 9"})
    assert company in admin.company_ids and company not in demo.company_ids
    assert company.id in env["auth.user"]._companies_of(admin.id)
    assert sent(env) == {f"user:{admin.id}"}
    root = env.ref("base.user_root")
    assert env["org.company"].create({"name": "Pier 10"}) not in root.company_ids


def test_the_users_of_a_company_are_chosen_on_it(env):
    admin, demo = env.ref("base.user_admin"), env.ref("base.user_demo")
    company = env["org.company"].with_user(admin).create({"name": "Pier 9"})
    env.cr.precommit.data.pop("sys.bus", None)
    company.write({"user_ids": [Command.link(demo.id)]})
    assert company in demo.company_ids
    assert sent(env) == {f"user:{demo.id}"}  # nothing changed for the administrator

    session, _token = env["sys.session"]._open(demo.id)
    session.context = {"allowed_company_ids": [company.id]}
    company.write({"user_ids": [Command.unlink(demo.id)]})
    assert company not in demo.company_ids
    assert "allowed_company_ids" not in session.context  # it was working there


def test_nobody_loses_the_company_they_work_in_by_default(env):
    demo = env.ref("base.user_demo")
    with pytest.raises(ValidationError, match="Demo User"):
        env.ref("base.main_company").write({"user_ids": [Command.unlink(demo.id)]})


def test_the_demo_has_companies_with_branches(env):
    main, harbour = env.ref("base.main_company"), env.ref("base.company_harbour")
    assert main.child_ids.mapped("name") == ["North Branch", "South Branch"]
    assert harbour.child_ids.mapped("name") == ["Harbour Jeddah"]
    assert env.ref("base.user_admin").company_ids == env["org.company"].search([])
    assert env.ref("base.user_demo").company_ids == main | main.child_ids
    week = env.ref("base.schedule_jeddah")
    assert week.weekly_hours == 40 and len(week.holiday_ids) == 4
