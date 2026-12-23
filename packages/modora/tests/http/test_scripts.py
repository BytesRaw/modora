# SPDX-License-Identifier: Apache-2.0
"""P18.4: scripts written in the client: who may write them and how, where they run, the time
limit, trying one, and that nothing stored runs while the server does not allow them."""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterator
from datetime import timedelta
from typing import Any

import pytest
from starlette.testclient import TestClient

from modora.data import Command
from modora.exceptions import AccessError, UserError, ValidationError
from modora.orm import Environment
from modora.orm.fields import Datetime
from modora.tests import run_jobs

from .conftest import ADMIN_PASSWORD

CODE = """\
for record in records:
    record.write({"notes": record.name + " seen"})
log("seen", len(records))
"""


@pytest.fixture
def allowed(server, databases) -> Iterator[None]:
    """Scripts are on, and the administrator is in the group."""
    registries = [databases["one"], server.registries.get(databases["one"].database)]
    with databases["one"].environment() as env:
        env.ref("base.user_admin").write(
            {"group_ids": [Command.link(env.ref("base.group_script").id)]}
        )
    for registry in registries:
        registry.allow_scripts = True
    yield
    for registry in registries:
        registry.allow_scripts = False
    with databases["one"].environment() as env:
        env.ref("base.user_admin").write(
            {"group_ids": [Command.unlink(env.ref("base.group_script").id)]}
        )


@pytest.fixture
def admin(client: TestClient, login: Callable[..., Any]) -> TestClient:
    login(client, "admin", ADMIN_PASSWORD)
    return client


def _post(client: TestClient, model: str, method: str, *args: Any, ids: Any = (), **kwargs: Any):
    body = {"ids": list(ids), "args": list(args), "kwargs": kwargs}
    return client.post(f"/rpc/{model}/{method}", json=body)


def _error(response: Any) -> tuple[int, str, str]:
    error = response.json()["error"]
    return response.status_code, error["type"], error["message"]


def _script(client: TestClient, code: str = CODE, **values: Any) -> int:
    values = {"name": "See orders", "model": "web.order", "code": code, **values}
    response = _post(client, "sys.script", "create", values)
    assert response.status_code == 200, response.text
    found = response.json()
    return found[0] if isinstance(found, list) else found


def _orders(env: Environment, *names: str) -> Any:
    return env["web.order"].create([{"name": name} for name in names])


def _sign_in_long_ago(env: Environment) -> None:
    import sqlalchemy as sa

    table = env["sys.session"]._sa_table
    env.cr.execute(sa.update(table).values(confirmed_at=Datetime.now() - timedelta(hours=1)))
    env.cr.commit()


# ---------------------------------------------------------------- who may write one
def test_off_by_default(admin, env) -> None:
    status, _type, message = _error(_post(admin, "sys.script", "create", {"name": "x"}))
    assert (status, "allow_scripts" in message) == (403, True)


def test_administrators_are_not_script_authors(allowed, admin, env) -> None:
    group = env.ref("base.group_script")
    assert group.id not in env.ref("base.group_admin")._with_implied()
    env.ref("base.user_admin").write({"group_ids": [Command.unlink(group.id)]})
    env.cr.commit()
    assert _error(_post(admin, "sys.script", "create", {"name": "x"}))[0] == 403


def test_saving_asks_to_sign_in_again(allowed, admin, env) -> None:
    _sign_in_long_ago(env)
    values = {"name": "See orders", "model": "web.order", "code": CODE}
    refused = _post(admin, "sys.script", "create", values)
    assert _error(refused)[:2] == (403, "ConfirmIdentity")
    wrong = admin.post("/web/session/confirm", json={"password": "wrong"})
    assert wrong.status_code == 403
    assert _error(_post(admin, "sys.script", "create", values))[1] == "ConfirmIdentity"
    right = admin.post("/web/session/confirm", json={"password": ADMIN_PASSWORD})
    assert right.status_code == 200, right.text
    script_id = _script(admin)
    _sign_in_long_ago(env)
    changed = _post(admin, "sys.script", "write", {"code": "pass"}, ids=[script_id])
    assert _error(changed)[1] == "ConfirmIdentity"


def test_confirming_cannot_be_written(allowed, admin, env) -> None:
    session = env["sys.session"].search([], limit=1)
    now = "2100-01-01 00:00:00"
    for response in (
        _post(admin, "sys.session", "write", {"confirmed_at": now}, ids=session.ids),
        _post(admin, "sys.session", "save", {"confirmed_at": now}, {"id": {}}, ids=session.ids),
    ):
        assert response.status_code in (400, 403), response.text
    with pytest.raises(AccessError):
        session.write({"confirmed_at": now})


def test_an_api_key_writes_no_script(allowed, client, api_key) -> None:
    client.headers["Authorization"] = f"Bearer {api_key('admin')}"
    status, _type, message = _error(_post(client, "sys.script", "create", {"name": "x"}))
    assert (status, "signed in" in message) == (403, True)


def test_no_other_way_leads_to_a_script(allowed, admin, env, databases) -> None:
    """Rights of the system, a freshly confirmed session of an author, and still no."""
    script_id = _script(admin)
    evil = {"code": "records.sudo().unlink()"}
    with pytest.raises(AccessError):  # code running as the system: rules, jobs, a module
        env["sys.script"].browse(script_id).write(evil)
    with pytest.raises(AccessError):
        env["sys.script"].create({"name": "x", **evil})
    # an action set to run as the system that writes scripts, run by the author
    step = {"kind": "set_values", "values": evil}
    with contextlib.suppress(UserError, ValueError):  # not even offered for the model
        action = env["sys.action"].create({
            "name": "Innocent", "type": "server", "res_model": "sys.script",
            "run_as": "system", "step_ids": [Command.create(step)],
        })  # fmt: skip
        env.cr.commit()
        result = _post(admin, "sys.action", "run", [script_id], ids=[action.id]).json()
        assert result["state"] == "failed"
    env.cr.commit()
    # an import, a copy, and jobs naming private methods
    _post(admin, "sys.script", "load", ["name", "code"], [["x", evil["code"]]])
    _post(admin, "sys.script", "copy", ids=[script_id])
    row = {"name": "x", "version": 1, "active": True, "time_limit": 10, **evil}
    for method, args in (("_insert_rows", [[row]]), ("write", [evil]), ("_store", [evil, "x"])):
        ids = [] if method == "_insert_rows" else [script_id]
        env["sys.job"]._enqueue(env["sys.script"].browse(ids), method, args, max_retries=0)
    env.cr.commit()
    run_jobs(env)
    env.cr.commit()
    env.invalidate_all()
    assert env["sys.script"].browse(script_id).code == CODE
    assert not env["sys.script"].search([("code", "=", evil["code"])])
    assert set(env["sys.script_version"].search([]).mapped("code")) <= {CODE, "pass"}


def test_what_a_script_may_not_contain(allowed, admin) -> None:
    for code in ("import os", "records._write({})", "env.cr.commit()", "for"):
        response = _post(admin, "sys.script", "create", {"name": "x", "code": code})
        status, kind, message = _error(response)
        assert (status, kind, message.startswith("Line 1")) == (422, "ValidationError", True)


def test_versions_are_kept_restored_and_audited(allowed, admin, env) -> None:
    script_id = _script(admin, name="Kept")
    write = _post(admin, "sys.script", "write", {"code": "pass"}, ids=[script_id])
    assert write.status_code == 200, write.text
    same = _post(admin, "sys.script", "write", {"code": "pass", "note": "x"}, ids=[script_id])
    assert same.status_code == 200
    script = env["sys.script"].browse(script_id)
    assert [(v.number, v.code) for v in script.version_ids] == [(2, "pass"), (1, CODE)]
    first = script.version_ids[-1]
    assert first.create_uid == env.ref("base.user_admin")
    restored = _post(admin, "sys.script_version", "action_restore", ids=[first.id])
    assert restored.status_code == 200, restored.text
    env.cr.commit()
    env.invalidate_all()
    assert (script.code, script.version, len(script.version_ids)) == (CODE, 3, 3)
    for model, record_id in (("sys.script", script_id), ("sys.script_version", first.id)):
        assert _post(admin, model, "unlink", ids=[record_id]).status_code in (400, 403)
    with pytest.raises(AccessError):
        first.write({"code": "x"})
    with pytest.raises(AccessError):
        env["sys.script_version"].create({"script_id": script_id, "number": 9, "code": "x"})
    told = env["sys.audit"].search(
        [("event", "=", "script"), ("res_id", "=", script_id)], order="id"
    )
    assert [" ".join(row.description.split()[1:3]) for row in told] == [
        "wrote script", "changed script", "changed the", "restored version",
    ]  # fmt: skip


def test_the_audit_log_cannot_be_switched_off_by_a_client(admin, env) -> None:
    before = env["sys.audit"].search_count([("event", "=", "group")])
    user, group = env.ref("base.user_demo"), env.ref("base.group_script")
    for command in (Command.link(group.id), Command.unlink(group.id)):
        response = admin.post("/rpc/auth.user/write", json={
            "ids": [user.id], "args": [{"group_ids": [command]}],
            "context": {"module_loading": True},
        })  # fmt: skip
        assert response.status_code == 200, response.text
    env.cr.commit()
    assert env["sys.audit"].search_count([("event", "=", "group")]) == before + 2


# ---------------------------------------------------------------- where one runs
def test_a_script_runs_from_all_three_places(allowed, admin, env) -> None:
    script_id = _script(admin)
    orders = _orders(env, "a", "b", "c")
    step = {"kind": "script", "script_id": script_id}
    # 1. an action on records, by an ordinary user
    action = env["sys.action"].create({
        "name": "See", "type": "server", "res_model": "web.order",
        "step_ids": [Command.create(step)],
    })  # fmt: skip
    env.cr.commit()
    result = _post(admin, "sys.action", "run", orders[:1].ids, ids=[action.id]).json()
    assert (result["state"], result["count"]) == ("done", 1), result
    # 2. an automation rule
    rule = env["sys.automation_rule"].create({
        "name": "See done orders", "model": "web.order", "trigger": "write",
        "write_fields": "state", "action_ids": [Command.create(step)],
    })  # fmt: skip
    env.cr.commit()
    env.invalidate_all()
    rule._queue(orders[1:2].ids)
    run_jobs(env)
    assert rule.run_ids.mapped("state") == ["done"], rule.run_ids.mapped("error")
    env.cr.commit()
    # 3. a scheduled action, whose script finds its records itself
    nightly = _script(
        admin, "for order in records.search([('name', '=', 'c')]):\n"
        "    order.write({'notes': 'c seen'})\nlog('ran as', env.user.login)",
        name="Nightly",
    )  # fmt: skip
    env.cr.commit()
    cron = env["sys.cron"].create({"name": "Nightly", "script_id": nightly})
    assert (cron.model, cron.method) == ("sys.script", "_run_scheduled")
    cron._queue_run()
    run_jobs(env)
    env.cr.commit()
    env.invalidate_all()
    assert orders.mapped("notes") == ["a seen", "b seen", "c seen"]
    runs = env["sys.automation_run"].search([("output", "!=", False)], order="id")
    assert runs.mapped("output")[-3:] == ["seen 1", "seen 1", "ran as __system__"]
    assert runs[-1].script_id.id == nightly
    rule.unlink()


def test_a_scheduled_action_has_a_script_or_a_method(allowed, admin, env) -> None:
    script_id = _script(admin)
    for values in (
        {"model": "sys.script", "method": "_insert_rows"},
        {"model": "sys.script", "method": "_run_scheduled", "args": [script_id]},
    ):
        with pytest.raises(ValidationError, match="either a script or a method"):
            env["sys.cron"].create({"name": "x", **values})


def test_a_step_takes_a_script_for_its_records(allowed, admin, env) -> None:
    script_id = _script(admin, model="auth.user", code="pass")
    with pytest.raises(ValidationError, match="is not for"):
        env["sys.action"].create({
            "name": "x", "type": "server", "res_model": "web.order",
            "step_ids": [Command.create({"kind": "script", "script_id": script_id})],
        })  # fmt: skip


def test_an_endless_loop_and_an_error_undo_the_run(allowed, admin, env) -> None:
    orders = _orders(env, "loop")
    env.cr.commit()
    for code, message in (
        ("while True: pass", "Line 2: stopped after 1 seconds."),
        ("1 / 0", "Line 2: ZeroDivisionError: division by zero"),
    ):
        script_id = _script(
            admin, f"records.write({{'notes': 'half'}})\n{code}", time_limit=1, name=code
        )
        env.cr.commit()
        action = env["sys.action"].create({
            "name": code, "type": "server", "res_model": "web.order",
            "step_ids": [Command.create({"kind": "script", "script_id": script_id})],
        })  # fmt: skip
        env.cr.commit()
        result = _post(admin, "sys.action", "run", orders.ids, ids=[action.id]).json()
        assert result["state"] == "failed"
        assert "Line" not in result["error"]  # users are told that it failed, no more
        env.cr.commit()
        env.invalidate_all()
        assert not orders.notes
        assert message in action.run_ids.error


@pytest.mark.pg
def test_a_slow_query_is_stopped(allowed, admin, env) -> None:
    if env.cr.dialect != "postgresql":  # MODORA_TEST_PG_URL may be set in a run on SQLite
        pytest.skip("PostgreSQL only")
    orders = _orders(env, "slow")
    env.cr.commit()
    names = "records.search([]).mapped('name')"
    result = _post(admin, "sys.script", "try_code", names, "web.order", orders.ids).json()
    assert result["state"] == "done"
    import sqlalchemy as sa

    limit = env.cr.execute(sa.text("SHOW statement_timeout")).scalar()
    assert limit == "0"  # the limit ends with the run


def test_with_the_option_off_nothing_stored_runs(allowed, admin, env, server, databases) -> None:
    script_id = _script(admin)
    orders = _orders(env, "off")
    action = env["sys.action"].create({
        "name": "Off", "type": "server", "res_model": "web.order",
        "step_ids": [Command.create({"kind": "script", "script_id": script_id})],
    })  # fmt: skip
    cron = env["sys.cron"].create({"name": "Off", "script_id": script_id})
    env.cr.commit()
    for registry in (databases["one"], server.registries.get(databases["one"].database)):
        registry.allow_scripts = False
    result = _post(admin, "sys.action", "run", orders.ids, ids=[action.id]).json()
    assert (result["state"], "switched off" in result["error"]) == ("failed", True)
    cron._queue_run()
    run_jobs(env)
    env.cr.commit()
    env.invalidate_all()
    assert not orders.notes
    last = env["sys.automation_run"].search([("script_id", "=", script_id)], limit=1)
    assert (last.state, "switched off" in last.error) == ("failed", True)
    refused = _post(admin, "sys.script", "try_code", CODE, "web.order", orders.ids)
    assert refused.status_code == 403


# ---------------------------------------------------------------- trying one
def test_trying_tells_the_changes_and_leaves_nothing(allowed, admin, env) -> None:
    orders = _orders(env, "one", "two", "three")
    env.cr.commit()
    jobs, logs = env["sys.job"].search_count([]), env["sys.automation_run"].search_count([])
    code = (
        "records[0].write({'state': 'done', 'notes': ''})\n"
        "records[1].unlink()\n"
        "new = env['web.order'].create({'name': 'four', 'quantity': 2})\n"
        "new.write({'quantity': 3})\n"
        "log('made', new.name, today().year > 2000)\n"
    )
    result = _post(admin, "sys.script", "try_code", code, "web.order", orders.ids).json()
    assert (result["state"], result["output"]) == ("done", ["made four True"]), result
    changes = {(c["kind"], c["name"]): c["fields"] for c in result["changes"]}
    assert set(changes) == {("write", "one"), ("unlink", "two"), ("create", "four")}
    state = env["web.order"]._fields["state"].string
    assert changes["write", "one"] == [
        {"name": "state", "label": state, "old": "draft", "new": "done"}
    ]
    assert {"3"} <= {field["new"] for field in changes["create", "four"]}
    assert {(c["kind"], c["count"]) for c in result["counts"]} == {
        ("write", 1), ("unlink", 1), ("create", 1),
    }  # fmt: skip
    env.cr.commit()
    env.invalidate_all()
    assert orders.mapped("state") == ["draft"] * 3
    assert not env["web.order"].search([("name", "=", "four")])
    assert env["sys.job"].search_count([]) == jobs
    assert env["sys.automation_run"].search_count([]) == logs
    tried = env["sys.audit"].search([("event", "=", "script")], order="id desc", limit=1)
    assert tried.values == {"code": code}


def test_trying_a_script_that_fails(allowed, admin, env) -> None:
    orders = _orders(env, "x")
    env.cr.commit()
    code = "log('before')\nrecords.write({'notes': 'x'})\nraise UserError('Not today')"
    result = _post(admin, "sys.script", "try_code", code, "web.order", orders.ids).json()
    assert (result["state"], result["error"], result["output"], result["changes"]) == (
        "failed", "Not today", ["before"], [],
    )  # fmt: skip


def test_trying_asks_to_sign_in_again(allowed, admin, env) -> None:
    _sign_in_long_ago(env)
    refused = _post(admin, "sys.script", "try_code", CODE, "web.order", [])
    assert _error(refused)[1] == "ConfirmIdentity"
