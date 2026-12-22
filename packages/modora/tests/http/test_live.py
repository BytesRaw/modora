# SPDX-License-Identifier: Apache-2.0
"""P13.9: clients hear of changed records and of who has one open, and a save over a newer
version is refused."""

from __future__ import annotations

import pytest

from modora.exceptions import ConflictError
from modora.orm import Environment
from modora.tests import assert_query_count


def _sent(env, channel: str) -> list[dict]:
    """The messages on ``channel`` the transaction would send."""
    env.flush_all()
    env.cr.precommit.run()
    return [message["payload"] for message in env["sys.bus"]._fetch([channel], 0)]


@pytest.fixture
def work(databases):
    """An environment whose changes are rolled back."""
    cr = databases["one"].cursor()
    try:
        cr.client = "page-1"
        yield Environment(cr, 1, {}, su=True)
    finally:
        cr.close()


def test_changes_are_told_once_per_model(work):
    before = len(_sent(work, "records:web.order"))
    orders = work["web.order"].create([{"name": f"LIVE-{i}"} for i in range(3)])
    orders.write({"notes": "x"})
    orders[0].write({"notes": "y"})
    gone = orders[2]
    gone.unlink()
    messages = _sent(work, "records:web.order")[before:]
    assert messages == [
        {"model": "web.order", "ids": sorted(orders.ids), "uid": 1, "client": "page-1"}
    ]
    work["web.order"].create([{"name": f"MANY-{i}"} for i in range(500)])
    assert _sent(work, "records:web.order")[-1]["ids"] is None  # too many to list
    work["sys.config"].set_param("live.test", "1")
    assert _sent(work, "records:sys.config") == []  # plumbing


def test_who_may_follow_records(work):
    demo = work.ref("base.user_demo")
    order = work["web.order"].create({"name": "LIVE-1"})
    work.flush_all()
    bus = work["sys.bus"].with_user(demo)
    asked = ["records:web.order", f"record:web.order:{order.id}", "records:sys.config",
             "records:no.model", "record:web.order:999999", "record:web.order:x", "record:",
             "records:"]  # fmt: skip
    assert bus._check_channels(asked) == asked[:2]
    nobody = work["auth.user"].create({"name": "Nobody", "login": "live-nobody"})
    assert work["sys.bus"].with_user(nobody)._check_channels(asked) == []
    assert not work["sys.bus"].with_user(nobody).announce("web.order", order.id, "open")


def test_a_page_says_which_record_it_has_open(work):
    demo = work.ref("base.user_demo")
    order = work["web.order"].create({"name": "LIVE-1"})
    assert work["sys.bus"].with_user(demo).announce("web.order", order.id, "open")
    assert _sent(work, f"record:web.order:{order.id}") == [
        {"uid": demo.id, "name": demo.display_name, "state": "open", "client": "page-1"}
    ]
    assert not work["sys.bus"].announce("web.order", 999999, "open")
    with pytest.raises(ValueError, match="unknown state"):
        work["sys.bus"].announce("web.order", order.id, "writing")


def test_a_save_over_a_newer_version_is_refused(work):
    demo = work.ref("base.user_demo")
    order = work["web.order"].create({"name": "LIVE-1", "notes": "first"})
    spec = {"name": {}, "notes": {}, "__version": {}}
    [mine] = order.read_spec(spec)
    [theirs] = order.with_user(demo).read_spec(spec)
    assert mine["__version"] == theirs["__version"]
    [saved] = order.with_user(demo).save({"notes": "of demo"}, spec, theirs["__version"])
    assert saved["notes"] == "of demo" and saved["__version"] != mine["__version"]
    with pytest.raises(ConflictError, match="changed this record while you were") as refused:
        order.save({"notes": "mine"}, spec, mine["__version"])
    assert refused.value.data == {"user": demo.display_name, "values": saved}
    # with the version it has now, or without one, the save goes through
    [again] = order.save({"notes": "mine"}, spec, saved["__version"])
    assert again["notes"] == "mine"
    order.save({"notes": "over"})


def test_two_saves_of_one_second_are_two_versions(env):
    """The time of a change is kept to the microsecond: a user's second save within a second
    used to have the version of the first, so an older form saved over it unseen."""
    order = env["web.order"].create({"name": "LIVE-FAST"})
    spec = {"notes": {}, "__version": {}}
    seen = [order.read_spec(spec)[0]["__version"]]
    for number in range(20):
        [row] = order.save({"notes": f"n{number}"}, spec, seen[-1])
        env.cr.commit()
        env.invalidate_all()
        assert order.read_spec(spec)[0]["__version"] == row["__version"]
        with pytest.raises(ConflictError):
            order.save({"notes": "older form"}, spec, seen[-1])
        seen.append(row["__version"])
    assert len(set(seen)) == 21


def test_the_version_costs_no_query(work):
    order = work["web.order"].create({"name": "LIVE-1"})
    work.flush_all()
    for spec in ({"name": {}}, {"name": {}, "__version": {}}):
        work.invalidate_all()
        with assert_query_count(work, 1):
            order.read_spec(spec)


def test_the_client_gets_the_other_values(client, login, rpc, env):
    login(client)
    [created] = rpc(client, "web.order", "save", args=[{"name": "LIVE-HTTP"}, {"__version": {}}])
    env["web.order"].browse(created["id"]).write({"notes": "y"})  # by somebody else
    env.cr.commit()
    csrf = client.get("/web/session/info").json()["csrf_token"]
    response = client.post(
        "/rpc/web.order/save",
        json={
            "ids": [created["id"]],
            "args": [{"notes": "z"}, {"notes": {}}, created["__version"]],
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["type"] == "ConflictError"
    assert error["data"]["values"] == {"id": created["id"], "notes": "y"}
