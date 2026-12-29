# SPDX-License-Identifier: Apache-2.0
"""P18.8: the customizations of a database as an addon, installed in another one."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from modora.addons.studio import export as studio_export
from modora.exceptions import AccessError, UserError, ValidationError
from modora.modules import data_loader
from modora.orm import Command

CONTACT = "contact.contact"


def item(tag: str, name: str) -> dict[str, str]:
    return {"tag": tag, "name": name}


def customize(env: Any) -> None:
    """A bit of everything, with conditions on records that a module made and on one that is
    only here."""
    studio = env["studio.customization"]
    industry = env.ref("contact.industry_agriculture")
    here = env["contact.industry"].create({"name": "Only here"})
    made = studio.add_field(CONTACT, {"string": "Shoe size", "field_type": "number"})["name"]
    when = {"when": [["industry_id", "in", [industry.id]]]}
    studio.apply(CONTACT, "form", [
        {"op": "add", "node": {"tag": "field", "attrs": {"name": made, "invisible": when}},
         "target": item("field", "email"), "position": "after"},
        {"op": "change", "item": item("field", "phone"), "set": {"string": "Call {me}",
         "required": {"when": [["name", "=", "{x}"], ["industry_id", "=", industry.id]]}}},
        {"op": "change", "item": item("field", "mobile"),
         "set": {"invisible": {"when": [["industry_id", "=", here.id]]}}},
        {"op": "remove", "item": item("field", "website")},
    ])  # fmt: skip
    studio.apply(CONTACT, "search", [
        {"op": "add", "node": {"tag": "filter", "attrs": {"string": "Farms", "domain":
         [["industry_id", "in", [industry.id]]], "rules": {"rules": [{"id": industry.id}]}}},
         "target": {"tag": "search"}, "position": "inside"},
    ])  # fmt: skip
    # buttons: with a condition on records, for a group, of what exists, and a counter
    admins = env.ref("base.group_admin").id
    farms = {"when": [["industry_id", "!=", industry.id]]}
    header = {"target": {"tag": "header"}, "position": "inside"}
    sets = {"kind": "set_values", "values": {"industry_id": industry.id, "ref": "Farm"}}
    studio.apply(CONTACT, "form", [
        {"op": "add", "node": {"tag": "button", "attrs": {"name": "studio_button_1",
         "string": "Now a farm", "does": {"kind": "run", "steps": [sets]}, "groups": [admins],
         "only": farms, "confirm": "Sure?"}}, **header},
        {"op": "add", "node": {"tag": "button", "attrs": {"name": "studio_button_2",
         "string": "Look up", "does": {"kind": "link", "url": "https://example.com/?q={name}"}}},
         **header},
        {"op": "add", "node": {"tag": "stat_button", "attrs": {"name": "studio_stat_button_1",
         "string": "Farmers", "does": {"kind": "open", "model": CONTACT, "link": "parent_id",
         "domain": [["industry_id", "=", industry.id]]}}},
         "target": {"tag": "stat_buttons"}, "position": "inside"},
    ], version=1)  # fmt: skip
    # custom fields a view shows by itself, one of them removed
    size = studio.add_field(CONTACT, {"string": "Hat size", "field_type": "number"})["name"]
    studio.add_field(CONTACT, {"string": "Glove size", "field_type": "char"})
    studio.apply(CONTACT, "list", [{"op": "remove", "item": item("field", size)}])
    # a view no module defines
    studio.apply(
        "contact.industry",
        "kanban",
        [{"op": "change", "item": {"tag": "kanban"}, "set": {"default_order": "name desc"}}],
    )
    step = {"kind": "set_values", "values": {"industry_id": industry.id}}
    env["sys.action"].create({
        "name": "Make it a farm", "type": "server", "res_model": CONTACT,
        "condition": [["industry_id", "!=", industry.id]],
        "group_ids": [Command.set([env.ref("base.group_admin").id])],
        "step_ids": [Command.create(step)],
    })  # fmt: skip
    env["sys.automation_rule"].create({
        "name": "New farms", "model": CONTACT, "trigger": "create",
        "domain": [["industry_id.name", "=", "Agriculture"]],
        "action_ids": [Command.create(step)],
    })  # fmt: skip
    env["sys.automation_rule"].create({
        "name": "Only for here", "model": CONTACT, "trigger": "create",
        "action_ids": [Command.create({"kind": "set_values", "values": {"industry_id": here.id}})],
    })  # fmt: skip
    root, tags = env.ref("contact.menu_root"), env.ref("contact.menu_tags")
    env["studio.menu"].apply({
        "add": [
            {"key": -1, "name": "Farming", "sequence": 1},
            {"key": -2, "name": "Farms", "parent_id": -1, "model": CONTACT,
             "domain": [["industry_id", "=", industry.id]]},
        ],
        "set": {str(root.id): {"name": "People", "group_ids": [env.ref("base.group_user").id]},
                str(tags.id): {"parent_id": -1}},
    })  # fmt: skip

    more_screens(env, industry)


def more_screens(env: Any, industry: Any) -> None:
    """P22.4 and P22.5: lines, a calendar beside the list, and a dashboard."""
    studio = env["studio.customization"]
    lines = {"tag": "list", "in": "child_ids/list"}
    people = {"tag": "field", "name": "child_ids"}
    form = studio.load(CONTACT, "form")
    studio.apply(CONTACT, "form", [
        {"op": "add", "node": {"tag": "field", "attrs": {"name": "website", "invisible":
         {"when": [["industry_id", "=", industry.id]]}}}, "target": lines, "position": "inside"},
        {"op": "own", "item": people, "type": "form"},
        {"op": "remove", "item": {"tag": "field", "name": "mobile", "in": "child_ids/form"}},
    ], version=form["version"])  # fmt: skip
    studio.apply(CONTACT, "calendar", [
        {"op": "change", "item": {"tag": "calendar"},
         "set": {"date_start": "write_date", "color": "country_id", "offered": True}},
    ])  # fmt: skip
    state = env["studio.menu"].apply({"add": [
        {"name": "Overview", "model": CONTACT, "dashboard": True},
        {"name": "Untouched", "model": "contact.tag", "dashboard": True},
    ]})  # fmt: skip
    menu = next(one["id"] for one in state["menus"] if one["name"] == "Overview")
    top = {"target": {"tag": "dashboard"}, "position": "inside"}
    studio.apply(CONTACT, "dashboard", [
        {"op": "add", "node": {"tag": "kpi", "attrs": {"name": "farms", "string": "Farms",
         "domain": [["industry_id", "=", industry.id]], "icon": "star"}}, **top},
        {"op": "add", "node": {"tag": "tile", "attrs": {"name": "sorts", "string": "Industries",
         "model": "contact.industry", "domain": [["id", "!=", industry.id]]}, "children": [
             {"tag": "list", "attrs": {}, "children": [
                 {"tag": "field", "attrs": {"name": "name"}}]}]}, **top},
        {"op": "change", "item": {"tag": "list", "in": "tile:sorts/list"},
         "set": {"default_order": "name desc"}},
        {"op": "change", "item": {"tag": "kpi", "name": "records"}, "set": {"icon": ""}},
    ], view_id=env["sys.menu"].browse(menu).action_id.view_id.id)  # fmt: skip


def opened(env: Any, name: str) -> Any:
    """What the menu ``name`` opens: the views it offers, and the first of them."""
    action = env["sys.menu"].search([("name", "=", name)]).action_id
    found = env["sys.action"].load_action(action.id)
    first = found["view_mode"].split(",")[0]
    view = env[found["res_model"]].get_views([[found["view_id"], first]])["views"][first]
    return found["view_mode"], named(view["arch"])


def screens(env: Any) -> Any:
    kinds = ("form", "search", "list", "calendar")
    views = env[CONTACT].get_views([[None, kind] for kind in kinds])["views"]
    # hidden or not there: the same for who looks at it
    columns = views["list"]["arch"]["children"]
    columns[:] = [one for one in columns if one["attrs"].get("column_invisible") is not True]
    board = env["contact.industry"].get_views([[None, "kanban"]])["views"]["kanban"]

    def names(menus: Any) -> Any:
        return [(menu["name"], names(menu["children"])) for menu in menus]

    # Technical has the studio's own menus in the first database only
    menus = [m for m in env["sys.menu"].load_menus() if m["name"] != "Settings"]
    contacts = env["sys.action"].load_action("contact.action_contacts")["view_mode"]
    more = [contacts, opened(env, "Overview"), opened(env, "Untouched"), opened(env, "Farms")[0]]
    archs = {kind: named(view["arch"]) for kind, view in views.items()}
    return archs, board["arch"], names(menus), more


def named(node: Any) -> Any:
    """A view without the names its actions have in this database only."""
    attrs = {key: value for key, value in node["attrs"].items()
             if key != "action_id" and not (key == "action" and "studio_" in node["attrs"]["name"])}  # fmt: skip
    return {"tag": node["tag"], "attrs": attrs, "children": [*map(named, node["children"])]}


@pytest.fixture
def exported(make_loader, tmp_path: Path) -> Any:
    loader = make_loader()
    loader.init()
    registry = loader.install(["contact", "studio"])
    with registry.environment() as env:
        customize(env)
    with registry.environment() as env:
        return screens(env), studio_export.export(env, "our_farm", title="Our farm")


def test_the_same_screens_in_an_empty_database(exported, other_loader, tmp_path) -> None:
    before, result = exported
    assert result.counts == {"fields": 3, "views": 10, "actions": 9, "rules": 1, "menus": 6}
    left = "\n".join(result.left_out)
    assert "change field mobile: Industry “Only here” was made in this database" in left
    assert "Automation rule Only for here" in left

    # no database ids: every number is an order, a size or a version
    text = "\n".join(result.files.values())
    assert not re.search(r"(?<!string)_id'?[^\n]{0,20}[ :=\[(]\d+", text.replace("Format(", ""))
    assert "Ref('contact.industry_agriculture')" in text
    assert "rules" not in result.files["data/views.py"]

    folder = tmp_path / "exported"
    studio_export.write(result, folder)
    with pytest.raises(UserError, match="exists already"):
        studio_export.write(result, folder)

    loader = other_loader(folder)
    loader.init()
    registry = loader.install(["our_farm"])
    assert "studio" not in registry.modules
    with registry.environment() as env:
        after = screens(env)
        # the one change that could not go along
        for arch in (before[0]["form"], after[0]["form"]):
            mobile = next(n for n in walk(arch) if n["attrs"].get("name") == "mobile")
            mobile["attrs"].pop("invisible", None)
        assert outline(after) == outline(before)
        assert after == before
        farm = env[CONTACT].create({"name": "Old MacDonald"})
        action = env["sys.action"].search([("name", "=", "Make it a farm")])
        assert action.step_ids.values == {"industry_id": env.ref("contact.industry_agriculture").id}
        buttons_work(env, farm)

    # and once more: nothing twice
    registry = loader.upgrade(["contact"])
    with registry.environment() as env:
        again = screens(env)
        for node in walk(again[0]["form"]):
            if node["attrs"].get("name") == "mobile":
                node["attrs"].pop("invisible", None)
        assert again == after
        assert len(env["sys.action"].search([("name", "=", "Make it a farm")]).step_ids) == 1


def buttons_work(env: Any, farm: Any) -> None:
    """The buttons do in this database what they did where they were made, for whom they did."""
    industry = env.ref("contact.industry_agriculture")
    form = env[CONTACT].get_views([[None, "form"]])["views"]["form"]["arch"]
    refs = {n["attrs"]["name"]: n["attrs"]["action"] for n in walk(form)
            if str(n["attrs"].get("name")).startswith("studio_") and "action" in n["attrs"]}  # fmt: skip
    assert all(ref.startswith("our_farm.button_") for ref in refs.values())
    actions = env["sys.action"]
    staff = env["auth.user"].create({
        "name": "Sam", "login": "sam",
        "group_ids": [Command.set([env.ref("base.group_user").id])]})  # fmt: skip
    seen = env[CONTACT].with_user(staff).get_views([[None, "form"]])["views"]["form"]["arch"]
    names = {n["attrs"].get("name") for n in walk(seen)}
    assert "studio_button_1" not in names
    assert {"studio_button_2", "studio_stat_button_1"} <= names
    make = env.ref(refs["studio_button_1"])
    with pytest.raises(AccessError):
        make.with_user(staff).run([farm.id])
    assert make.run([farm.id])["count"] == 1
    assert (farm.industry_id, farm.ref) == (industry, "Farm")
    with pytest.raises(UserError, match="not for the selected records"):
        make.run([farm.id])  # it is one now
    env[CONTACT].create([
        {"name": "Hand", "parent_id": farm.id, "industry_id": industry.id},
        {"name": "Lawyer", "parent_id": farm.id},
    ])  # fmt: skip
    counter = refs["studio_stat_button_1"]
    assert actions.count_related([counter], farm.id) == {counter: 1}
    found = actions.load_action(refs["studio_button_2"], farm.id)
    assert found["url"] == "https://example.com/?q=Old%20MacDonald"


def walk(node: Any) -> Any:
    yield node
    for child in node["children"]:
        yield from walk(child)


def outline(seen: Any) -> list[str]:
    """The nodes of the screens, a line each: a difference is easy to read."""
    archs = [*seen[0].values(), seen[1]]
    lines = [f"{n['tag']} {n['attrs']}" for arch in archs for n in walk(arch)]
    return [*lines, str(seen[2]), *map(str, seen[3])]


def test_scripts_only_when_asked(make_loader, other_loader, tmp_path) -> None:
    loader = make_loader()
    loader.init()
    registry = loader.install(["contact", "studio"])
    code = "for record in records:\n    record.name = 'it\\'s {done}'\n"
    with registry.environment() as env:
        token = data_loader._loading.set("test")  # as an addon's data file writes one
        try:
            script = env["sys.script"].create({"name": "Mark", "model": CONTACT, "code": code})
        finally:
            data_loader._loading.reset(token)
        env["sys.action"].create({
            "name": "Mark them", "type": "server", "res_model": CONTACT,
            "step_ids": [Command.create({"kind": "script", "script_id": script.id})],
        })  # fmt: skip
        with pytest.raises(UserError, match="nothing to export"):
            studio_export.export(env, "marks")
        result = studio_export.export(env, "marks", scripts=True)
    studio_export.write(result, tmp_path / "scripts")
    other = other_loader(tmp_path / "scripts")
    other.init()
    registry = other.install(["marks"])
    with registry.environment() as env:
        found = env.ref("marks.script_mark")
        assert (found.code, found.version) == (code, 1)
        assert env.ref("marks.action_mark_them").step_ids.script_id == found
    other.upgrade(["marks"])


def test_names_that_are_refused(make_loader) -> None:
    loader = make_loader()
    loader.init()
    registry = loader.install(["contact", "studio"])
    with registry.environment() as env:
        for name in ("../x", "Our", "class", "", "a" * 60):
            with pytest.raises(ValidationError, match="Invalid module name"):
                studio_export.export(env, name)
        with pytest.raises(ValidationError, match="is installed"):
            studio_export.export(env, "contact")
        with pytest.raises(UserError, match="nothing to export"):
            studio_export.export(env, "empty")


def test_fields_of_every_kind_travel_and_survive_an_upgrade(
    make_loader, other_loader, tmp_path
) -> None:
    loader = make_loader()
    loader.init()
    registry = loader.install(["crm", "studio"])
    deal, target = "crm.deal", "crm.target.month"

    with registry.environment() as env:
        add, admins = env["studio.customization"].add_field, env.ref("base.group_admin").id
        add(deal, {"string": "Helper", "field_type": "many2one", "relation": CONTACT})
        add(CONTACT, {"string": "Deals", "field_type": "one2many", "relation": deal,
                      "inverse_name": "custom_helper"})  # fmt: skip
        add(deal, {"string": "Twice", "field_type": "number", "formula": "1 * 2"})
        add(CONTACT, {"string": "Value", "field_type": "number",
                      "formula": "sum(custom_deals.custom_twice)"})  # fmt: skip
        add(deal, {"string": "Code", "field_type": "char", "unique": True, "required": True,
                   "group_ids": [Command.set([admins])]})  # fmt: skip
        add(deal, {"string": "Mail", "field_type": "related",
                   "related": "custom_helper.email"})  # fmt: skip
        add(deal, {"string": "Boxes", "field_type": "integer", "default_value": "3"})
        add(target, {"string": "Double", "field_type": "monetary", "formula": "amount * 2"})
        only_here = env["auth.group"].create({"name": "Here"})
        add(deal, {"string": "Secret", "field_type": "char", "group_ids": [only_here.id]})
        env["sys.custom_field"].search([("name", "=", "custom_value")]).write(
            {"sequence": 1, "indexed": True}
        )
        result = studio_export.export(env, "our_fields")
    assert result.counts == {"fields": 8}
    assert ["Secret" in line and "Here" in line for line in result.left_out] == [True]
    studio_export.write(result, tmp_path / "fields")

    other = other_loader(tmp_path / "fields")
    other.init()
    registry = other.install(["our_fields"])
    assert "crm" in registry.modules

    def works(env: Any) -> None:
        ann = env[CONTACT].search([("email", "=", "ann@example.com")])
        assert ann.custom_value == 4 and len(ann.custom_deals) == 2
        assert ann.custom_deals.mapped("custom_mail") == ["ann@example.com"] * 2
        assert ann.custom_deals.mapped("custom_boxes") == [3, 3]
        assert env[CONTACT].search([("custom_value", ">", 3)]) == ann
        assert not env["sys.custom_field"].search([]).filtered("problem")
        code = env["sys.custom_field"].search([("name", "=", "custom_code")])
        assert code.group_ids == env.ref("base.group_admin")
        assert code.unique and code.required

    with registry.environment() as env:
        ann = env[CONTACT].create({"name": "Ann", "email": "ann@example.com"})
        env[deal].create(
            [{"name": f"D{i}", "custom_helper": ann.id, "custom_code": f"C{i}"} for i in range(2)]
        )
        env.flush_all()
        env.invalidate_all()
        works(env)
    registry = other.upgrade(["contact", "crm", "our_fields"])
    with registry.environment() as env:
        works(env)
