# SPDX-License-Identifier: Apache-2.0
"""P18.3: actions on records made in Settings: who sees them, on which records, whose rights,
one run for the whole selection, and the run log."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from modora.data import Command
from modora.exceptions import AccessError, MissingError, UserError, ValidationError
from modora.orm import Environment, Registry
from modora.tests import assert_query_count


@pytest.fixture(scope="module")
def registry(install_modules) -> Iterator[Registry]:
    with install_modules("contact", "mail", with_demo=True) as registry:
        yield registry


@pytest.fixture
def env(registry: Registry) -> Iterator[Environment]:
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {}, su=True)
    finally:
        cr.close()


@pytest.fixture
def demo(env: Environment) -> Environment:
    return env(user=env.ref("base.user_demo").id, su=False)


def _action(env: Environment, *steps: dict, **values):
    return env["sys.action"].create({
        "name": "Mark as reviewed", "type": "server", "res_model": "contact.contact",
        "step_ids": [Command.create(step) for step in steps or [
            {"kind": "set_values", "values": {"function": "Reviewed"}}
        ]],
        **values,
    })  # fmt: skip


def _contacts(env: Environment, count: int, **values):
    return env["contact.contact"].create([{"name": f"C{i}", **values} for i in range(count)])


def test_an_action_runs_once_on_the_whole_selection(env: Environment, demo: Environment) -> None:
    action = _action(env)
    few, many = _contacts(env, 10), _contacts(env, 1000)
    mine = demo["sys.action"].browse(action.id)
    mine.run(few.ids)  # fills the caches of the access rules
    counts = []
    for records in (few, many):
        env.flush_all()
        env.invalidate_all()
        demo["contact.contact"].check_access("read")
        before = env.cr.query_count
        result = mine.run(records.ids)
        env.flush_all()
        counts.append(env.cr.query_count - before)
        assert (result["state"], result["count"], result["skipped"]) == ("done", len(records), 0)
    assert counts[1] <= counts[0] + 1, counts
    assert set(many.mapped("function")) == {"Reviewed"}
    run = env["sys.automation_run"].search([("action_id", "=", action.id)], limit=1)
    assert (run.state, run.record_count, run.user_id) == ("done", 1000, demo.user)


def test_users_outside_its_groups_neither_see_nor_call_it(
    env: Environment, demo: Environment
) -> None:
    action = _action(env, group_ids=[Command.set([env.ref("base.group_admin").id])])
    contacts = _contacts(env, 1)
    offered = demo["contact.contact"].get_views([[None, "list"]])["models"]["contact.contact"]
    assert action.id not in [a["id"] for a in offered["record_actions"]]
    assert not demo["sys.action"].search([("id", "=", action.id)])
    with pytest.raises(AccessError):
        demo["sys.action"].load_action(action.id)
    with pytest.raises(AccessError):
        demo["sys.action"].browse(action.id).run(contacts.ids)
    admin = env(user=env.ref("base.user_admin").id, su=False)
    models = admin["contact.contact"].get_views([[None, "form"]])["models"]
    assert action.id in [a["id"] for a in models["contact.contact"]["record_actions"]]
    # a menu whose action the user may not see is left out, and does not break the others
    root = env["sys.menu"].create({"name": "Only admins", "action_id": action.id})
    assert root.id not in [menu["id"] for menu in demo["sys.menu"].load_menus()]


def test_only_on_the_records_it_is_for(env: Environment, demo: Environment) -> None:
    action = _action(env, condition=[["is_company", "=", True]])
    people, firms = _contacts(env, 2), _contacts(env, 3, is_company=True)
    mine = demo["sys.action"].browse(action.id)
    result = mine.run((people + firms).ids)
    assert (result["count"], result["skipped"]) == (3, 2)
    assert not any(people.mapped("function"))
    with pytest.raises(UserError, match="not for the selected records"):
        mine.run(people.ids)
    actions = demo["sys.action"]
    assert action.id in actions.matching_actions("contact.contact", firms[0].id)
    assert action.id not in actions.matching_actions("contact.contact", people[0].id)


def test_with_the_rights_of_the_user_or_of_the_system(env: Environment, demo: Environment) -> None:
    values = {"kind": "set_values", "values": {"comment": "Seen"}}
    company = env.ref("base.main_company")
    step = {"kind": "set_values", "values": {"name": "Renamed"}}
    action = _action(env, step, res_model="org.company")
    failed = demo["sys.action"].browse(action.id).run(company.ids)
    assert failed["state"] == "failed" and "allowed" in failed["error"]
    assert company.name != "Renamed"
    run = env["sys.automation_run"].search([("action_id", "=", action.id)], limit=1)
    assert run.state == "failed" and run.error.startswith("AccessError")
    action.run_as = "system"
    assert demo["sys.action"].browse(action.id).run(company.ids)["state"] == "done"
    assert company.name == "Renamed"
    assert values


def test_a_failing_step_undoes_the_run(env: Environment) -> None:
    contacts = _contacts(env, 2)
    action = _action(
        env,
        {"kind": "set_values", "values": {"function": "First"}, "sequence": 1},
        {"kind": "set_values", "values": {"name": False}, "sequence": 2},
    )
    result = action.run(contacts.ids)
    assert result["state"] == "failed" and result["error"]
    assert not any(contacts.mapped("function"))


def test_a_message_step_posts_as_the_user(env: Environment, demo: Environment) -> None:
    contact = _contacts(env, 1)
    action = _action(env, {"kind": "message", "body": "Called"})
    demo["sys.action"].browse(action.id).run(contact.ids)
    message = env["mail.message"].search(
        [("res_model", "=", "contact.contact"), ("res_id", "=", contact.id)], limit=1
    )
    assert "Called" in message.body and message.create_uid == demo.user


def test_checks(env: Environment) -> None:
    with pytest.raises(ValidationError, match="step or a method"):
        env["sys.action"].create(
            {"name": "Nothing", "type": "server", "res_model": "contact.contact"}
        )
    with pytest.raises(ValidationError, match="no field"):
        _action(env, {"kind": "set_values", "values": {"nope": 1}})
    with pytest.raises(ValidationError, match="valid domain"):
        _action(env, condition=[["nope", "=", 1]])
    with pytest.raises(ValidationError, match="one automation rule or one action"):
        env["sys.automation_action"].create({"kind": "set_values", "values": {"name": "x"}})
    window = env.ref("contact.action_contacts")
    with pytest.raises(MissingError):
        window.run([1])


def test_offering_actions_costs_one_look_up(env: Environment, demo: Environment) -> None:
    _action(env)
    contacts = demo["contact.contact"]
    contacts._client_record_actions()
    with assert_query_count(env, 2):  # the actions, their groups
        env.invalidate_all()
        assert contacts._client_record_actions()
