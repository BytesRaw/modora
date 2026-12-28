# SPDX-License-Identifier: Apache-2.0
# pyright: reportOptionalMemberAccess=false
"""P23.6: a meeting held as a call, joined from the event and from its reminder."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from modora.exceptions import UserError
from modora.orm import Command, Environment

KEY = "0123456789abcdef-page-"


@pytest.fixture(scope="module")
def registry(install_modules):
    with install_modules("discuss", "agenda") as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.rollback()
        cr.close()


@pytest.fixture
def people(env):
    group = env.ref("base.group_user").id
    users = env["auth.user"].create(
        [{"name": name, "login": name.lower(), "group_ids": [Command.link(group)]}
         for name in ("Ana", "Ben", "Cleo")]
    )  # fmt: skip
    users._contacts()
    return users


def meeting(env, owner, *others, **values):
    now = datetime.now(UTC).replace(tzinfo=None, second=0, microsecond=0)
    return env["agenda.event"].with_user(owner).create({
        "name": "Plans", "start": now + timedelta(minutes=9), "stop": now + timedelta(minutes=39),
        "in_discuss": True,
        "attendee_ids": [Command.create({"contact_id": user.contact_id.id}) for user in others],
        **values,
    })  # fmt: skip


def test_it_is_installed_with_both(env):
    assert "in_discuss" in env["agenda.event"]._fields


def test_the_call_is_the_same_for_everybody_and_rings_nobody(env, people):
    ana, ben, cleo = people
    event = meeting(env, ana, ben)
    opened = [event.with_user(user).action_join_call() for user in (ana, ben)]
    assert opened[0] == opened[1]
    room = env["discuss.room"].browse(int(opened[0]["url"].split("/")[-1].split("?")[0]))
    assert opened[0]["url"].endswith("?call=meet") and room.kind == "direct"
    call = room.with_user(ben).join_call(KEY + "b", ring=False)["call"]
    assert call["waits"] and [p["name"] for p in call["people"]] == ["Ben"]
    assert len(room.with_user(ana).join_call(KEY + "a", ring=False)["call"]["people"]) == 2

    for user, can in ((ana, True), (ben, True), (cleo, False)):
        env.invalidate_all()  # each request computes it for its own user
        assert event.with_user(user).can_join is can
    with pytest.raises(UserError, match="take part"):
        event.with_user(cleo).action_join_call()


def test_who_has_no_call(env, people):
    ana, ben, _cleo = people
    alone = meeting(env, ana)
    assert not alone.can_join
    with pytest.raises(UserError, match="2 to"):
        alone.action_join_call()
    without = meeting(env, ana, ben, in_discuss=False)
    assert not without.can_join
    with pytest.raises(UserError, match="no call"):
        without.action_join_call()


def test_the_reminder_leads_to_the_call(env, people):
    ana, ben, _cleo = people
    event = meeting(env, ana, ben)
    plain = meeting(env, ana, ben, in_discuss=False)
    env["agenda.event"]._cron_remind()
    items = env["mail.inbox"].search([("kind", "=", "reminder"), ("user_id", "=", ben.id)])
    urls = {item.res_id: item.url for item in items}
    assert urls[event.id] == event.with_user(ben).action_join_call()["url"]
    assert urls[plain.id].endswith(f"/{plain.id}")


def test_the_choice_reaches_the_series(env, people):
    ana, ben, _cleo = people
    event = meeting(env, ana, ben, repeat="daily", repeat_end="count", repeat_count=3)
    assert event.series_id.event_ids.mapped("in_discuss") == [True] * 3
