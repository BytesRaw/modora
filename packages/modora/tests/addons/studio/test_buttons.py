# SPDX-License-Identifier: Apache-2.0
"""P22.2, P22.3: buttons and counters made in the client: what they do, for whom, and what
becomes of them."""

from __future__ import annotations

from typing import Any

import pytest

from modora.exceptions import AccessError, UserError, ValidationError
from modora.orm import Command, Environment
from modora.tests import assert_query_count

MODEL = "contact.contact"
ONLY = {"when": [["custom_reviewed", "=", False]]}
DOES = {"kind": "run", "steps": [{"kind": "set_values", "values": {"custom_reviewed": True}}]}


@pytest.fixture(scope="module")
def registry(install_modules):
    with install_modules("contact", "studio", "agenda") as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.close()


def user(env, *groups):
    ids = [env.ref(name).id for name in groups]
    return env["auth.user"].create(
        {"name": groups[-1], "login": "-".join(groups), "group_ids": [Command.set(ids)]}
    )


@pytest.fixture
def studio(env):
    """The studio, for an administrator."""
    env["sys.custom_field"].create(
        {"model": MODEL, "string": "Reviewed", "field_type": "boolean"}
    )  # fmt: skip
    admin = user(env, "base.group_admin", "base.group_user")
    return env["studio.customization"].with_user(admin)


def button(tag="button", target=None, position="inside", **attrs: Any) -> dict[str, Any]:
    attrs = {"string": "Mark as reviewed", "does": DOES, **attrs}
    return {"op": "add", "node": {"tag": tag, "attrs": attrs},
            "target": target or {"tag": "header"}, "position": position}  # fmt: skip


def seen(env, who, type_="form"):
    """The buttons ``who`` gets on contacts."""
    arch = env[MODEL].with_user(who).get_views([[None, type_]])["views"][type_]["arch"]
    found = []

    def walk(node):
        if node["tag"] in ("button", "stat_button"):
            found.append(node["attrs"])
        for child in node["children"]:
            walk(child)

    walk(arch)
    return {one["string"]: one for one in found if "string" in one}


def test_mark_as_reviewed(env, studio) -> None:
    reviewers = env["auth.group"].create({"name": "Reviewers"})
    member, other = [env["auth.user"].create({
        "name": name, "login": name, "group_ids": [Command.set([env.ref("base.group_user").id])],
    }) for name in ("member", "other")]  # fmt: skip
    member.group_ids = [Command.link(reviewers.id)]
    studio.apply(MODEL, "form", [button(
        groups=[reviewers.id], only=ONLY, confirm="Mark it as reviewed?", icon="check",
        **{"class": "md-primary"},
    )])  # fmt: skip
    got = seen(env, member)["Mark as reviewed"]
    assert got["type"] == "action"
    assert got["action_type"] == "server"
    assert got["confirm"] == "Mark it as reviewed?"
    assert got["invisible"]  # it goes once the contact is reviewed
    assert "Mark as reviewed" not in seen(env, other)

    contact = env[MODEL].create({"name": "Ann"})
    action = env["sys.action"].browse(got["action_id"])
    with pytest.raises(AccessError):
        action.with_user(other).run([contact.id])
    assert not contact.custom_reviewed
    assert action.with_user(member).run([contact.id])["state"] == "done"
    contact.invalidate_recordset()
    assert contact.custom_reviewed
    with pytest.raises(UserError, match="not for the selected"):
        action.with_user(member).run([contact.id])  # it is reviewed now
    # offered by the button alone
    described = env[MODEL].with_user(member).get_views([[None, "form"]])["models"][MODEL]
    assert "Mark as reviewed" not in [one["name"] for one in described["record_actions"]]


def test_a_header_only_where_there_is_none(env, studio) -> None:
    TAG, GO = "contact.tag", {"kind": "link", "url": "/web/contacts"}

    def headers():
        arch = env[TAG].get_views([[None, "form"]])["views"]["form"]["arch"]
        return [child for child in arch["children"] if child["tag"] == "header"]

    assert not headers()
    studio.apply(TAG, "form", [button(string="One", does=GO), button(string="Again", does=GO)])
    assert [b["attrs"]["string"] for b in headers()[0]["children"]] == ["One", "Again"]
    # a module brings one: the buttons go there
    primary = env.ref("contact.tag_form")
    env["sys.view"].create({
        "name": "x.header", "model": TAG, "type": "form", "mode": "extension",
        "inherit_id": primary.id, "arch": {"tag": "inherit", "attrs": {}, "children": [
            {"tag": "xpath", "attrs": {"expr": "//sheet[not(ancestor::field)]",
                                       "position": "before"},
             "children": [{"tag": "header", "attrs": {}, "children": []}]}]},
    })  # fmt: skip
    env["sys.view"]._check_models([TAG])
    assert len(headers()) == 1
    assert len(headers()[0]["children"]) == 2


def test_versions_cover_what_a_button_does(env, studio) -> None:
    actions = env["sys.action"]
    made = [("customization_id", "!=", False)]
    before = actions.search_count(made)
    studio.preview(MODEL, "form", [button()])
    assert actions.search_count(made) == before  # a preview makes nothing
    one = studio.apply(MODEL, "form", [button()])
    item = {"tag": "button", "name": "studio_button_1"}
    action = actions.search(made)
    assert (action.name, action.condition) == ("Mark as reviewed", None)
    two = studio.apply(MODEL, "form", [{"op": "change", "item": item, "set": {"only": ONLY}}],
                       one["version"])  # fmt: skip
    assert len(two["operations"]) == 1
    assert action.condition == ONLY["when"]
    studio.undo(MODEL, "form", two["version"])
    assert not action.condition
    with pytest.raises(UserError, match="belongs to a button"):
        action.write({"name": "Mine"})
    studio.reset(MODEL, "form", 1)
    assert not actions.search(made)


def test_only_administrators_make_buttons_that_change_records(env, studio) -> None:
    author = env["studio.customization"].with_user(user(env, "studio.group_studio"))
    with pytest.raises(AccessError, match="may make actions"):
        author.apply(MODEL, "form", [button()])
    assert author.choices(MODEL)["may_run"] is False
    state = studio.apply(MODEL, "form", [button()])
    item = {"tag": "button", "name": "studio_button_1"}
    with pytest.raises(AccessError):
        author.apply(MODEL, "form", [{"op": "change", "item": item, "set": {"only": ONLY}}],
                     state["version"])  # fmt: skip
    # what it looks like, and buttons that open things, are for everybody who customizes
    link = button(string="Map", does={"kind": "link", "url": "https://maps.example/?q={city}"})
    state = author.apply(MODEL, "form", [
        {"op": "change", "item": item, "set": {"string": "Reviewed"}}, link,
    ], state["version"])  # fmt: skip
    assert len(state["operations"]) == 2
    state = author.undo(MODEL, "form", state["version"])  # the button stays as it is
    # one that an administrator took away does not come back by undoing that
    state = studio.apply(MODEL, "form", [{"op": "remove", "item": item}], state["version"])
    with pytest.raises(AccessError, match="may make actions"):
        author.undo(MODEL, "form", state["version"])
    assert len(studio.undo(MODEL, "form", state["version"])["operations"]) == 1


def test_buttons_that_open_print_and_link(env, studio) -> None:
    ann = env[MODEL].create({"name": "Ann", "city": "São & Co"})
    child = env[MODEL].create({"name": "Bob", "parent_id": ann.id})
    studio.apply(MODEL, "form", [
        button(string="Map", does={"kind": "link", "url": "https://maps.example/?q={city}"},
               only={"when": [["city", "!=", False]]}),
        button(string="People", does={"kind": "open", "model": MODEL, "link": "parent_id",
                                      "domain": [["active", "=", True]]}),
    ])  # fmt: skip
    who = user(env, "base.group_user")
    found = seen(env, who)
    load = env["sys.action"].with_user(who).load_action
    assert (
        load(found["Map"]["action"], ann.id)["url"] == "https://maps.example/?q=S%C3%A3o%20%26%20Co"
    )
    with pytest.raises(UserError, match="not for this record"):
        load(found["Map"]["action"], child.id)
    people = load(found["People"]["action"], ann.id)
    assert env[MODEL].search(people["domain"]) == child
    assert people["context"] == {"default_parent_id": ann.id}


@pytest.mark.parametrize(
    "wrong",
    [
        {"kind": "link", "url": "javascript:alert(1)"},
        {"kind": "run", "steps": []},
        {"kind": "run", "steps": [{"kind": "script", "script_id": 1}]},
        {"kind": "run", "steps": [{"kind": "set_values", "values": {"nope": 1}}]},
        {"kind": "run", "steps": [{"kind": "call_method", "method": "unlink"}]},
        {"kind": "open", "model": "no.such"},
        {"kind": "open", "model": MODEL, "link": "industry_id"},
        {"kind": "open", "model": MODEL, "domain": [["nope", "=", 1]]},
        {"kind": "print", "report": "no.report"},
        {"kind": "action", "action": 999999},
        {"kind": "explode"},
    ],
)
def test_what_a_button_cannot_do(env, studio, wrong) -> None:
    with pytest.raises(ValidationError):
        studio.apply(MODEL, "form", [button(does=wrong)])


def test_buttons_in_the_rows_of_a_list(env, studio) -> None:
    studio.apply(MODEL, "list", [button(target={"tag": "list"}, only=ONLY)])
    got = seen(env, user(env, "base.group_user"), "list")["Mark as reviewed"]
    assert got["action_type"] == "server"


def test_the_buttons_of_modules_keep_what_they_do(env, studio) -> None:
    item = {"tag": "button", "name": "action_x"}
    with pytest.raises(ValidationError, match="its module"):
        studio.preview(MODEL, "form", [{"op": "change", "item": item, "set": {"groups": [1]}}])


def test_when_the_field_goes(env, studio) -> None:
    studio.apply(MODEL, "form", [button(), button(string="Map", does={
        "kind": "link", "url": "https://maps.example/"})])  # fmt: skip
    env["sys.custom_field"].search([("name", "=", "custom_reviewed")]).unlink()
    who = user(env, "base.group_user")
    assert [name for name in ("Map", "Mark as reviewed") if name in seen(env, who)] == ["Map"]
    row = env["studio.customization"].search([])
    assert "custom_reviewed" in row.problems
    assert env["sys.action"].search([("customization_id", "=", row.id)]).mapped("name") == ["Map"]


def test_when_its_groups_go(env, studio) -> None:
    groups = [env["auth.group"].create({"name": name}) for name in ("A", "B")]
    studio.apply(MODEL, "form", [button(groups=[group.id for group in groups])])
    action = env["sys.action"].search([("customization_id", "!=", False)])
    groups[0].unlink()
    env["sys.view"]._check_models([])
    assert action.group_ids == groups[1]
    groups[1].unlink()
    env["sys.view"]._check_models([])
    assert "groups it was for are gone" in env["studio.customization"].search([]).problems
    assert not action.exists()  # never one that is open to everyone


def test_a_chosen_action(env, studio) -> None:
    group = env["auth.group"].create({"name": "Closers"})
    action = env["sys.action"].create({
        "name": "Close", "type": "server", "res_model": MODEL, "confirm": "Close it?",
        "group_ids": [Command.set([group.id])],
        "step_ids": [Command.create({"kind": "set_values", "values": {"active": False}})],
    })  # fmt: skip
    assert [action.id, "Close", "server"] in studio.choices(MODEL)["actions"]
    state = studio.apply(MODEL, "form", [
        button(string="Close", does={"kind": "action", "action": action.id})])  # fmt: skip
    who = user(env, "base.group_user")
    assert "Close" not in seen(env, who)
    who.group_ids = [Command.link(group.id)]
    assert seen(env, who)["Close"]["confirm"] == "Close it?"
    with pytest.raises(ValidationError, match="set in Settings"):
        studio.apply(MODEL, "form", [
            button(groups=[group.id], does={"kind": "action", "action": action.id}),
        ], state["version"])  # fmt: skip
    action.unlink()
    assert "Close" not in seen(env, who)


# -------------------------------------------------------------------- counters
def counter(model, link, **attrs: Any) -> dict[str, Any]:
    domain = attrs.pop("domain", [])
    does = {"kind": "open", "model": model, "link": link, "domain": domain}
    return button("stat_button", {"tag": "stat_buttons"}, string=attrs.pop("string"), does=does,
                  **attrs)  # fmt: skip


def test_a_counter_shows_what_the_list_shows(env, studio) -> None:
    ann = env[MODEL].create({"name": "Ann"})
    env[MODEL].create([
        {"name": "B", "parent_id": ann.id}, {"name": "C", "parent_id": ann.id, "city": "Riyadh"},
        {"name": "D", "parent_id": ann.id, "active": False},
    ])  # fmt: skip
    studio.apply(MODEL, "form", [
        counter(MODEL, "parent_id", string="All people"),
        counter(MODEL, "parent_id", string="In Riyadh", domain=[["city", "=", "Riyadh"]]),
        counter("agenda.attendee", "contact_id", string="Our meetings"),
    ])  # fmt: skip
    everything, narrow = studio.env.user, user(env, "base.group_user")
    # employees see the people of Riyadh only, administrators everybody
    rule = env.ref("contact.access_contact_user")
    rule.copy({"group_id": env.ref("base.group_admin").id})
    rule.domain = "['|', ('parent_id', '=', False), ('city', '=', 'Riyadh')]"
    numbers = []
    for who in (everything, narrow):
        found = seen(env, who)
        refs = [one["action"] for one in found.values() if one.get("counts")]
        actions = env["sys.action"].with_user(who)
        counts = actions.count_related(refs, ann.id)
        for ref in refs:
            opened = actions.load_action(ref, ann.id)
            listed = env[opened["res_model"]].with_user(who).search_count(opened["domain"])
            assert counts[ref] == listed
        numbers.append([counts[found[name]["action"]] for name in ("All people", "In Riyadh")])
    assert numbers == [[2, 1], [1, 1]]


def test_counters_take_one_query_per_model(env, studio) -> None:
    ann = env[MODEL].create({"name": "Ann"})
    studio.apply(MODEL, "form", [
        counter(MODEL, "parent_id", string="People"),
        counter(MODEL, "parent_id", string="In Riyadh", domain=[["city", "=", "Riyadh"]]),
        counter(MODEL, "parent_id", string="Elsewhere", domain=[["city", "!=", "Riyadh"]]),
        counter("agenda.attendee", "contact_id", string="Our meetings"),
    ])  # fmt: skip
    who = user(env, "base.group_user")
    refs = [one["action"] for one in seen(env, who).values() if one.get("counts")]
    actions = env["sys.action"].with_user(who)
    actions.count_related(refs, ann.id)
    # the actions, and a query for each of the two models
    with assert_query_count(env, 3):
        actions.count_related(refs, ann.id)
