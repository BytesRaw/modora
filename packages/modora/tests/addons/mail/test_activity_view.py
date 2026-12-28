# SPDX-License-Identifier: Apache-2.0
"""P13.4: the activity view (records by kind of activity), the fields that search records by
what there is to do about them, and the top bar's counter of activities due."""

from __future__ import annotations

from datetime import timedelta

import pytest

from modora.exceptions import AccessError
from modora.orm import Environment, fields
from modora.tests import assert_query_count
from modora.views import ViewError, validate

TODAY = fields.Date.today()


@pytest.fixture(scope="module")
def registry(install_modules):
    with install_modules("mail", with_demo=True) as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        root = Environment(cr, 1, {}, su=True)
        yield root(user=root.ref("base.user_admin").id, su=False)
    finally:
        cr.close()


@pytest.fixture
def people(env):
    names = ["Late", "Now", "Later", "Free"]
    contacts = env["contact.contact"].create([{"name": f"Board {n}"} for n in names])
    late, now, later, _free = contacts
    demo = env.ref("base.user_demo").id
    late.activity_schedule(kind="mail.kind_call", date_deadline=TODAY - timedelta(days=2))
    late.activity_schedule("Write", date_deadline=TODAY + timedelta(days=9), user_id=demo)
    now.activity_schedule(kind="mail.kind_email", date_deadline=TODAY)
    later.activity_schedule(kind="mail.kind_call", date_deadline=TODAY + timedelta(days=3))
    return contacts


BOARD = [("name", "=like", "Board %")]


def names(records):
    return sorted(record.name.removeprefix("Board ") for record in records)


def test_next_activity_fields(env, people):
    late, now, later, free = people
    assert [r.activity_state for r in people] == ["overdue", "today", "planned", None]
    assert late.activity_date == TODAY - timedelta(days=2)
    assert not free.activity_date and not free.activity_user_ids
    assert late.activity_user_ids.ids == [env.uid, env.ref("base.user_demo").id]
    # finishing the first one moves to the next
    env["mail.activity"].search([("res_id", "=", late.id), ("kind_id", "!=", False)]).action_done()
    assert late.activity_state == "planned"
    assert later.activity_state == "planned" and now.activity_state == "today"


def test_search_by_next_activity(env, people):
    contacts = env["contact.contact"]

    def found(*condition):
        return names(contacts.search([*BOARD, condition]))

    assert found("activity_state", "=", "overdue") == ["Late"]
    assert found("activity_state", "=", "today") == ["Now"]
    assert found("activity_state", "=", "planned") == ["Later"]
    assert found("activity_state", "=", False) == ["Free"]
    assert found("activity_state", "!=", False) == ["Late", "Later", "Now"]
    assert found("activity_state", "in", ["overdue", "today"]) == ["Late", "Now"]
    assert found("activity_state", "not in", ["overdue", "today"]) == ["Free", "Later"]
    assert found("activity_date", "=", TODAY) == ["Now"]
    assert found("activity_date", "<", TODAY) == ["Late"]
    assert found("activity_date", ">=", TODAY) == ["Later", "Now"]
    assert found("activity_date", ">", TODAY) == ["Later"]
    assert found("activity_date", "=", False) == ["Free"]
    demo = env.ref("base.user_demo").id
    assert found("activity_user_ids", "in", [demo]) == ["Late"]
    assert found("activity_user_ids", "in", [env.uid]) == ["Late", "Later", "Now"]
    assert found("activity_user_ids", "=", False) == ["Free"]


def test_board(env, people):
    late, now, later, _free = people
    board = env["contact.contact"].activity_board(BOARD, spec={"email": {}})
    assert board["length"] == 3
    assert [r["id"] for r in board["records"]] == [late.id, now.id, later.id]  # most urgent first
    assert board["records"][0]["display_name"] == "Board Late" and "email" in board["records"][0]
    call = env.ref("mail.kind_call").id
    assert call in [kind["id"] for kind in board["kinds"]]
    of_late = [a for a in board["activities"] if a["res_id"] == late.id]
    assert [(a["kind_id"], a["state"]) for a in of_late] == [(call, "overdue"), (None, "planned")]
    # a page, and one user's activities
    page = env["contact.contact"].activity_board(BOARD, limit=1, offset=1)
    assert page["length"] == 3 and [r["id"] for r in page["records"]] == [now.id]
    demo = env.ref("base.user_demo").id
    own = env["contact.contact"].activity_board(BOARD, user_id=demo)
    assert [r["id"] for r in own["records"]] == [late.id]
    assert [a["user_id"] for a in own["activities"]] == [demo]
    nothing = env["contact.contact"].activity_board([("id", "=", 0)])
    assert nothing["length"] == 0 and nothing["records"] == nothing["activities"] == []


def test_board_queries_do_not_grow(env):
    contacts = env["contact.contact"].create([{"name": f"Board {i:03}"} for i in range(60)])
    contacts.activity_schedule("Call back", date_deadline=TODAY)
    board = env["contact.contact"].activity_board
    board(BOARD, limit=60)
    env.invalidate_all()
    with assert_query_count(env, 8):
        assert len(board(BOARD, limit=60)["records"]) == 60


def test_board_follows_the_record_rules(env, people):
    _late, now, later, _free = people
    demo = env(user=env.ref("base.user_demo").id)
    rights = env["sys.access"].sudo().search([("model", "=", "contact.contact")])
    rights.write({"domain": "[('name', '!=', 'Board Late')]"})
    board = demo["contact.contact"].activity_board(BOARD)
    assert [r["id"] for r in board["records"]] == [now.id, later.id] and board["length"] == 2
    assert {a["res_id"] for a in board["activities"]} == {now.id, later.id}
    rights.unlink()
    with pytest.raises(AccessError):
        demo["contact.contact"].activity_board(BOARD)


def test_done_from_the_view_logs_and_settles_the_counter(env, people):
    _late, now, *_ = people
    activity = env["mail.activity"].search([("res_id", "=", now.id), ("date_deadline", "=", TODAY)])
    mine = env["mail.activity"].load_mine(limit=100)
    row = next(a for a in mine if a["id"] == activity.id)
    assert row["state"] == "today" and row["board"] is True
    assert row["url"] == f"/web/contacts/{now.id}"
    # its notice in the inbox is counted apart, and read once the activity is done
    env["mail.activity"]._cron_due()
    before = env["mail.inbox"].load()
    assert before["unread_due"] >= 1
    activity.action_done(feedback="Sent it")
    after = env["mail.inbox"].load()
    assert after["unread_due"] == before["unread_due"] - 1
    assert after["unread"] == before["unread"] - 1
    logged = now.message_fetch()["messages"][0]
    assert "Done:" in logged["body"] and "Sent it" in logged["body"]


def test_the_users_hear_about_their_activities(env, people):
    def heard(uid):
        env.cr.precommit.run()
        messages = env["sys.bus"].sudo()._fetch([f"user:{uid}"], 0)
        return [m for m in messages if m["type"] == "mail.activity/changed"]

    demo = env.ref("base.user_demo").id
    before, demo_before = len(heard(env.uid)), len(heard(demo))
    activity = env["mail.activity"].search([("res_id", "=", people[1].id)])
    activity.write({"user_id": demo})  # both: the one it was taken from and the one who has it
    assert len(heard(env.uid)) > before and len(heard(demo)) > demo_before


def test_views(env):
    described = env["contact.contact"].get_views([[None, "activity"]])["views"]["activity"]
    assert described["arch"]["tag"] == "activity"
    action = env["sys.action"].load_action("contact.action_contacts")
    assert action["view_mode"] == "kanban,list,activity,form"
    from modora import ui

    with pytest.raises(ViewError, match="has no activities"):
        validate(ui.activity(), type(env["contact.tag"]), "activity")
    with pytest.raises(ValueError, match="has no activities"):
        env["contact.tag"].get_views([[None, "activity"]])


def test_today_is_the_same_day_everywhere(env, people, monkeypatch):
    """The state of an activity and its notice go by one calendar, whatever the time zone of the
    server: around midnight the server's own date is another one."""
    _late, _now, later, *_ = people
    activity = env["mail.activity"].search([("res_id", "=", later.id)])
    day = activity.date_deadline
    monkeypatch.setattr(fields.Date, "today", staticmethod(lambda *_: day))
    env.invalidate_all()
    assert activity.state == "today" and later.activity_state == "today"
    assert env["contact.contact"].search([("activity_state", "=", "today")]) == later
    env["mail.activity"]._cron_due()
    assert activity.due_notified


def test_due_when_it_is_that_day_where_the_user_is(env, people, monkeypatch):
    """At 22:00 UTC it is the next day in Riyadh, and still the same one in New York."""
    _late, _now, later, *_ = people
    day = TODAY + timedelta(days=3)
    before = day - timedelta(days=1)

    def today(*args):
        source = getattr(args[0], "env", args[0]) if args else None
        return day if source is not None and source.zone.key == "Asia/Riyadh" else before

    monkeypatch.setattr(fields.Date, "today", staticmethod(today))
    activity = env["mail.activity"].search([("res_id", "=", later.id)])
    here = later.with_context(tz="Asia/Riyadh")
    assert here.activity_state == "today"
    assert here.search([("activity_state", "=", "today")]) == later
    env.invalidate_all()  # a request has one time zone
    assert later.with_context(tz="America/New_York").activity_state == "planned"
    user = activity.user_id.sudo()
    user.tz = "America/New_York"
    env["mail.activity"]._cron_due()
    assert not activity.due_notified
    user.tz = "Asia/Riyadh"
    env["mail.activity"]._cron_due()
    assert activity.due_notified
