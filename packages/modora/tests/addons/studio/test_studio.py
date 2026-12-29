# SPDX-License-Identifier: Apache-2.0
# pyright: reportOptionalMemberAccess=false
"""P18.5: customizing a view: versions, undo, restoring, rights and custom fields."""

from __future__ import annotations

import pytest

from modora.exceptions import AccessError, ConflictError, UserError, ValidationError
from modora.orm import Command, Environment
from modora.orm import custom_fields as cf
from modora.tests import assert_query_count

MODEL = "contact.contact"


@pytest.fixture(scope="module")
def registry(install_modules):
    with install_modules("contact", "studio") as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.close()
        with registry.cursor() as own:  # forget the fields a test made
            registry.custom_stamp = None
            cf.sync(registry, own)


def user(env, *groups):
    ids = [env.ref(name).id for name in groups]
    return env["auth.user"].create(
        {"name": "U", "login": groups[0], "group_ids": [Command.set(ids)]}
    )


@pytest.fixture
def studio(env):
    """The studio for a user who may customize screens."""
    return env["studio.customization"].with_user(user(env, "studio.group_studio"))


def form(env, **context):
    views = env[MODEL].with_context(**context).get_views([[None, "form"]])
    return views["views"]["form"]["arch"]


def fields_of(arch):
    if arch["tag"] == "field":  # not those of its subviews
        return [arch["attrs"]["name"]]
    found = []
    for child in arch["children"]:
        found += fields_of(child)
    return found


def remove(name):
    return {"op": "remove", "item": {"tag": "field", "name": name}}


def label(name, text):
    return {"op": "change", "item": {"tag": "field", "name": name}, "set": {"string": text}}


def test_customize_undo_and_back_to_the_original(env, studio):
    before = form(env)
    one = studio.apply(MODEL, "form", [remove("mobile")])
    assert (one["version"], one["can_undo"]) == (1, True)
    assert "mobile" not in fields_of(form(env))
    # everyone sees it, and nobody with the views as the modules define them
    assert "mobile" not in fields_of(form(env(user=user(env, "base.group_user").id, su=False)))
    assert form(env, without_customizations=True) == before

    two = studio.apply(MODEL, "form", [remove("website")], one["version"])
    assert [o["item"]["name"] for o in two["operations"]] == ["mobile", "website"]
    assert env["sys.view"].search_count([("custom", "=", True)]) == 1  # one extension per view

    undone = studio.undo(MODEL, "form", two["version"])
    assert (undone["version"], len(undone["operations"])) == (1, 1)
    # going on after an undo makes a new version, whose undo skips what was undone
    three = studio.apply(MODEL, "form", [label("phone", "Call")], 1)
    assert three["version"] == 3
    assert studio.undo(MODEL, "form", 3)["version"] == 1

    original = studio.reset(MODEL, "form", 1)
    assert original["operations"] == []
    assert form(env) == before
    assert studio.undo(MODEL, "form", original["version"])["version"] == 1
    assert "mobile" not in fields_of(form(env))
    while studio.load(MODEL, "form")["can_undo"]:
        studio.undo(MODEL, "form", studio.load(MODEL, "form")["version"])
    assert form(env) == before
    with pytest.raises(UserError, match="nothing to undo"):
        studio.undo(MODEL, "form", 0)


def test_two_administrators(env, studio):
    studio.apply(MODEL, "form", [remove("mobile")])
    with pytest.raises(ConflictError, match="Somebody else"):
        studio.apply(MODEL, "form", [remove("website")])
    with pytest.raises(ConflictError):
        studio.reset(MODEL, "form", 0)


def test_rights(env, studio):
    plain = env["studio.customization"].with_user(user(env, "base.group_user"))
    for call in (lambda: plain.load(MODEL, "form"),
                 lambda: plain.apply(MODEL, "form", [remove("mobile")]),
                 lambda: plain.reset(MODEL, "form", 0)):  # fmt: skip
        with pytest.raises(AccessError):
            call()
    studio.apply(MODEL, "form", [remove("mobile")])
    row = studio.search([])
    assert row.title and row.state == "on"
    # the operations change only through the studio
    with pytest.raises(AccessError):
        row.write({"operations": []})
    with pytest.raises(AccessError):
        studio.env["sys.view"].create({"name": "x", "model": MODEL, "type": "form", "arch": {}})
    row.action_original()
    assert row.state == "none"


def test_what_does_not_fit_is_refused(env, studio):
    for wrong in (remove("nope"), label("nope", "x")):
        with pytest.raises(ValidationError, match="does not fit"):
            studio.apply(MODEL, "form", [wrong])
    with pytest.raises(UserError, match="does not change activity"):
        studio.apply(MODEL, "activity", [remove("name")])


def test_adding_what_the_view_has_moves_it(env, studio):
    add = {"op": "add", "node": {"tag": "field", "attrs": {"name": "name"}},
           "target": {"tag": "field", "name": "phone"}, "position": "after"}  # fmt: skip
    assert [o["op"] for o in studio.apply(MODEL, "form", [add])["operations"]] == ["move"]
    names = fields_of(form(env))
    assert names[names.index("phone") + 1] == "name"
    assert names.count("name") == 1


def test_a_deleted_custom_field_leaves_the_screen(env, studio):
    field = env["sys.custom_field"].create({"model": MODEL, "string": "Shoe size"})
    studio.apply(MODEL, "form", [
        {"op": "add", "node": {"tag": "field", "attrs": {"name": "custom_shoe_size"}},
         "target": {"tag": "field", "name": "phone"}, "position": "after"},
        label("phone", "Call"),
    ])  # fmt: skip
    names = fields_of(form(env))
    assert names[names.index("phone") + 1] == "custom_shoe_size"
    assert names.count("custom_shoe_size") == 1  # not again where custom fields are listed
    field.unlink()
    assert "custom_shoe_size" not in fields_of(form(env))
    row = env["studio.customization"].search([])
    assert row.state == "partly"
    assert "custom_shoe_size" in row.problems
    kept = studio.load(MODEL, "form")
    assert [b["change"] for b in kept["broken"]] == ["move field custom_shoe_size"]


def test_fields_with_rules_and_formulas(env, studio):
    rules = {"required": True, "unique": True, "default_value": "3", "group_ids": []}
    made = studio.add_field(MODEL, {"string": "Boxes", "field_type": "integer", **rules})
    assert made["name"] == "custom_boxes" and made["fields"]["custom_boxes"]["required"]
    twice = {"string": "Twice", "field_type": "integer", "formula": "custom_boxes * 2"}
    assert studio.add_field(MODEL, twice)["fields"]["custom_twice"]["readonly"]
    assert studio.add_field(MODEL, twice)["name"] == "custom_twice_2"
    contact = env[MODEL].create({"name": "Ann", "custom_boxes": 4})
    assert contact.custom_twice == 8
    with pytest.raises(ValidationError, match="custom_twice"):
        studio.add_field(MODEL, {**twice, "string": "Nothing", "formula": "custom_twice.x"})
    with pytest.raises(ValidationError, match="needs a label"):
        studio.add_field(MODEL, {**twice, "calculation": 4})


def test_a_formula_reads_only_what_its_author_may(env, studio):
    """A field shows its value to everyone who sees it: who makes it must see what it reads."""
    secret = {"string": "Secret", "group_ids": [env.ref("base.group_admin").id]}
    env["sys.custom_field"].create({"model": MODEL, **secret})
    env[MODEL].create({"name": "Ann", "custom_secret": "Hush"})
    leak = {"string": "Leak", "field_type": "char", "formula": "'! ' + custom_secret"}
    with pytest.raises(AccessError, match="Secret"):
        studio.add_field(MODEL, leak)
    path = {"string": "Theirs", "field_type": "related", "related": "parent_id.custom_secret"}
    with pytest.raises(AccessError, match="Secret"):
        studio.add_field(MODEL, path)
    author = env["sys.custom_field"].with_user(studio.env.user)
    helped = author.formula_help(MODEL, leak["formula"], None, {"field_type": "char"})
    assert "Secret" in helped["problem"] and helped["preview"] is None
    assert author.formula_help(MODEL, "name", None, {"field_type": "char"})["preview"]
    with pytest.raises(AccessError):
        env["sys.custom_field"].with_user(user(env, "base.group_user")).fields_for(
            MODEL, "currency"
        )


def test_a_group_with_fields_of_its_own_stays(env):
    group = env["auth.group"].create({"name": "Buyers"})
    field = env["sys.custom_field"].create(
        {"model": MODEL, "string": "Cost", "group_ids": [group.id]}
    )
    with pytest.raises(UserError, match="Cost"):
        group.unlink()
    field.unlink()
    assert group.unlink()


def test_a_view_no_module_defines(env, studio):
    model = "sys.lang"
    assert env[model].get_views([[None, "kanban"]])["views"]["kanban"]["id"] is None
    loaded = studio.load(model, "kanban")
    assert loaded["view_id"] is None
    name = next(n["attrs"]["name"] for n in loaded["arch"]["children"] if n["tag"] == "field")
    done = studio.apply(model, "kanban", [label(name, "Language")])
    view = env[model].get_views([[None, "kanban"]])["views"]["kanban"]
    assert view["id"] == done["view_id"]


def test_showing_a_customized_view_costs_nothing(env, studio):
    studio.apply(MODEL, "form", [remove("mobile")])
    form(env)
    with assert_query_count(env, 0):
        env["sys.view"]._client_view(MODEL, "form", None)


def test_preview_changes_nothing(env, studio):
    before = form(env)
    changes = [remove("mobile"), {"op": "change", "item": {"tag": "field", "name": "phone"},
                                  "set": {"invisible": {"when": [["is_company", "=", True]]}}}]  # fmt: skip
    seen = studio.preview(MODEL, "form", changes)
    assert "mobile" not in fields_of(seen["arch"])
    assert seen["expressions"]["field:phone"] == {"invisible": "is_company == True"}
    # conditions modules wrote are shown as written
    assert seen["expressions"]["field:function"] == {"invisible": "is_company"}
    assert [o["op"] for o in seen["operations"]] == ["remove", "change"]
    assert form(env) == before
    assert studio.load(MODEL, "form")["version"] == 0
    with pytest.raises(ValidationError, match="does not fit"):
        studio.preview(MODEL, "form", [remove("nope")])


def test_new_fields(env, studio):
    made = studio.add_field(MODEL, {"string": "Shoe size", "field_type": "number"})
    assert made["name"] == "custom_shoe_size"
    assert made["fields"]["custom_shoe_size"]["type"] == "float"
    again = studio.add_field(MODEL, {"string": "Shoe size", "field_type": "char"})
    assert again["name"] == "custom_shoe_size_2"
    assert studio.add_field(MODEL, {"string": "Größe"})["name"].startswith("custom_gr")
    assert studio.add_field(MODEL, {"string": "尺寸"})["name"] == "custom_field"
    with pytest.raises(ValidationError):
        studio.add_field(MODEL, {"string": " "})
    with pytest.raises(ValidationError):
        studio.add_field(MODEL, {"string": "X", "indexed": True})
    with pytest.raises(UserError):
        studio.add_field("sys.lang", {"string": "X"})
    with pytest.raises(AccessError):
        env["studio.customization"].with_user(user(env, "base.group_user")).add_field(
            MODEL, {"string": "X"}
        )
    loaded = studio.load(MODEL, "form")
    assert loaded["custom"] is True
    assert MODEL in dict(loaded["relations"])


def test_forgetting_what_no_longer_fits(env, studio):
    field = env["sys.custom_field"].create({"model": MODEL, "string": "Shoe size"})
    state = studio.apply(MODEL, "form", [label("custom_shoe_size", "Size"), remove("mobile")])
    field.unlink()
    state = studio.load(MODEL, "form")
    assert len(state["broken"]) == 1
    state = studio.forget_broken(MODEL, "form", state["version"])
    assert (state["broken"], len(state["operations"])) == ([], 1)
    assert "mobile" not in fields_of(form(env))


def test_open_pages_are_told(env, studio):
    studio.apply(MODEL, "form", [remove("mobile")])
    told = [m for m in env.cr.precommit.data.get("sys.bus", []) if m["channel"] == "broadcast"]
    assert told[0]["message"] == {"type": "views/changed", "payload": {"model": MODEL}}


# -------------------------------------------------------- lists, boards, searches (P18.7)
def shown(env, view_type):
    views = env[MODEL].get_views([[None, view_type]])
    return views["views"][view_type]["arch"]


def item(tag, name):
    return {"tag": tag, "name": name}


def test_customizing_a_list(env, studio) -> None:
    before = fields_of(shown(env, "list"))
    assert "ref" not in before
    first = item("field", before[0])
    studio.apply(MODEL, "list", [
        {"op": "add", "node": {"tag": "field", "attrs": {"name": "ref"}}, "target": first,
         "position": "after"},
        {"op": "change", "item": item("field", "ref"), "set": {"optional": "hide"}},
        {"op": "change", "item": {"tag": "list"}, "set": {"default_order": "ref desc"}},
        {"op": "remove", "item": item("field", before[2])},
    ])  # fmt: skip
    arch = shown(env, "list")
    assert fields_of(arch) == [before[0], "ref", before[1], *before[3:]]
    assert arch["attrs"]["default_order"] == "ref desc"
    assert arch["children"][1]["attrs"]["optional"] == "hide"
    with pytest.raises(ValidationError, match="numeric"):
        studio.apply(MODEL, "list", [
            {"op": "change", "item": item("field", "ref"), "set": {"sum": "Total"}},
        ], 1)  # fmt: skip


def test_customizing_a_board(env, studio) -> None:
    studio.apply(MODEL, "kanban", [
        {"op": "add", "node": {"tag": "field", "attrs": {"name": "ref"}},
         "target": item("field", "email"), "position": "before"},
        {"op": "remove", "item": item("field", "city")},
        {"op": "change", "item": {"tag": "kanban"}, "set": {"default_group_by": "industry_id"}},
    ])  # fmt: skip
    arch = shown(env, "kanban")
    names = fields_of(arch)
    assert names[names.index("ref") + 1] == "email"
    assert "city" not in names
    assert arch["attrs"]["default_group_by"] == "industry_id"


def test_customizing_a_search(env, studio) -> None:
    domain = [["is_company", "=", True]]
    rules = {"match": "all", "rules": [{"field": "is_company", "operator": "yes"}]}
    node = {"tag": "filter", "attrs": {"string": "Only firms", "domain": domain, "rules": rules}}
    state = studio.apply(MODEL, "search", [
        {"op": "add", "node": node, "target": {"tag": "search"}, "position": "inside"},
        {"op": "add", "node": {"tag": "group_by", "attrs": {"field": "function"}},
         "target": {"tag": "search"}, "position": "inside"},
        {"op": "add", "node": {"tag": "field", "attrs": {"name": "website"}},
         "target": {"tag": "search"}, "position": "inside"},
    ])  # fmt: skip
    added = {one["attrs"].get("name"): one for one in shown(env, "search")["children"]}
    assert added["studio_filter_1"]["attrs"]["domain"] == domain
    assert "rules" not in added["studio_filter_1"]["attrs"]
    assert added["studio_group_by_1"]["attrs"]["field"] == "function"
    assert "website" in added
    # the editor gets the rules back
    assert state["operations"][0]["node"]["attrs"]["rules"] == rules
    with pytest.raises(ValidationError, match="does not fit"):
        studio.apply(MODEL, "search", [
            {"op": "add", "node": {"tag": "filter", "attrs": {"string": "Bad", "domain":
             [["nothing", "=", 1]]}}, "target": {"tag": "search"}, "position": "inside"},
        ], 1)  # fmt: skip


def test_a_search_with_custom_fields_of_every_kind(env, studio) -> None:
    node = {"tag": "filter", "attrs": {"string": "Firms", "domain": [["is_company", "=", True]]}}
    studio.apply(MODEL, "search", [
        {"op": "add", "node": node, "target": {"tag": "search"}, "position": "inside"}])  # fmt: skip
    for kind in ("char", "number", "date", "boolean", "selection", "many2one"):
        studio.add_field(MODEL, {
            "string": f"Kind {kind}", "field_type": kind,
            "selection": "a: A" if kind == "selection" else False,
            "relation": MODEL if kind == "many2one" else False,
        })  # fmt: skip
    names = [one["attrs"].get("name") for one in shown(env, "search")["children"]]
    assert "studio_filter_1" in names
    assert "custom_kind_char" in names
