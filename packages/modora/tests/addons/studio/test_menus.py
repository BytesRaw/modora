# SPDX-License-Identifier: Apache-2.0
"""P18.7: menus arranged in the client: names, order, places, groups, new ones."""

from __future__ import annotations

import pytest

from modora.exceptions import AccessError, ValidationError
from modora.orm import Command, Environment
from modora.tests import assert_query_count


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


def user(env, *groups):
    ids = [env.ref(name).id for name in groups]
    return env["auth.user"].create(
        {"name": "U", "login": groups[0], "group_ids": [Command.set(ids)]}
    )


@pytest.fixture
def menus(env):
    """The menu editor for a user who may customize screens."""
    someone = user(env, "studio.group_studio", "base.group_admin")
    return env["studio.menu"].with_user(someone)


def tree(menus, **context):
    """The menus the user sees, as ``{name: {name: …}}``."""

    def names(nodes):
        return {node["name"]: names(node["children"]) for node in nodes}

    return names(menus.env["sys.menu"].with_context(**context).load_menus())


def test_rename_move_order_and_hide(env, menus) -> None:
    app, tags = env.ref("contact.menu_root"), env.ref("contact.menu_tags")
    industries = env.ref("contact.menu_industries")
    first = tree(menus)
    state = menus.apply({"set": {
        str(app.id): {"name": "People", "sequence": 50000},
        str(tags.id): {"parent_id": app.id, "sequence": 1},
        str(industries.id): {"hidden": True},
    }})  # fmt: skip
    seen = tree(menus)
    assert list(seen)[-1] == "People"
    assert next(iter(seen["People"])) == "Tags"
    assert "Industries" not in str(seen)
    # the menus themselves are as their module defines them
    assert (app.name, industries.active) == ("Contacts", True)
    assert tree(menus, without_customizations=True) == first
    shown = {one["id"]: one for one in state["menus"]}
    assert shown[app.id]["original"]["name"] == "Contacts"
    assert shown[industries.id]["hidden"] and shown[industries.id]["changed"]

    # what is again as the module says is no change; the rest goes back together
    menus.apply({"set": {str(app.id): {"name": "Contacts"}}})
    assert menus.sudo().search([("menu_id", "=", app.id)]).changes == {"sequence": 50000}
    menus.apply({"restore": [app.id, tags.id, industries.id]})
    assert tree(menus) == first
    assert not menus.sudo().search([])


def test_groups_of_a_menu(env, menus) -> None:
    app = env.ref("contact.menu_root")
    demo = user(env, "base.group_user")
    of_demo = env["studio.menu"].with_user(demo)
    assert "Contacts" in tree(of_demo)
    menus.apply({"set": {str(app.id): {"group_ids": [env.ref("base.group_admin").id]}}})
    assert "Contacts" not in tree(of_demo)
    assert "Contacts" in tree(menus)
    with pytest.raises(ValidationError, match="groups"):
        menus.apply({"set": {str(app.id): {"group_ids": [999999]}}})


def test_a_new_menu_opens_records(env, menus) -> None:
    app = env.ref("contact.menu_root")
    domain = [["is_company", "=", True]]
    state = menus.apply({"add": [{"name": "Companies", "parent_id": app.id,
                                  "model": "contact.contact", "domain": domain}]})  # fmt: skip
    made = next(one for one in state["menus"] if one["made"])
    assert (made["name"], made["opens"]) == ("Companies", "Companies")
    assert list(tree(menus)["Contacts"])[-1] == "Companies"
    action = env["sys.menu"].browse(made["id"]).action_id
    opened = menus.env["sys.action"].load_action(action.id)
    assert (opened["res_model"], opened["domain"]) == ("contact.contact", domain)
    assert opened["view_mode"] == "list,kanban,form"

    # a menu of a module is not deleted, one made here is, with its action
    with pytest.raises(ValidationError, match="hidden, not deleted"):
        menus.apply({"delete": [app.id]})
    menus.apply({"delete": [made["id"]]})
    assert not action.exists()
    for wrong, message in (
        ({"name": "", "model": "contact.contact"}, "needs a name"),
        ({"name": "X", "model": "contact.nothing"}, "Choose what"),
        ({"name": "X", "model": "contact.contact", "parent_id": 0}, "above it"),
    ):
        with pytest.raises(ValidationError, match=message):
            menus.apply({"add": [wrong]})


def test_a_new_app_with_menus_of_modules_and_its_own(env, menus) -> None:
    tags = env.ref("contact.menu_tags")
    menus.apply({
        "add": [
            {"key": -1, "name": "Sales", "sequence": 1},
            {"key": -2, "name": "Firms", "parent_id": -1, "model": "contact.contact"},
        ],
        "set": {str(tags.id): {"parent_id": -1, "sequence": 5}},
    })  # fmt: skip
    seen = tree(menus)
    assert next(iter(seen)) == "Sales"
    assert list(seen["Sales"]) == ["Tags", "Firms"]
    app = next(row.menu_id for row in menus.sudo().search([("made", "=", True)])
               if row.menu_id.name == "Sales")  # fmt: skip
    with pytest.raises(ValidationError, match="menus below it"):
        menus.apply({"delete": [app.id]})


def test_a_menu_below_itself_is_refused(env, menus) -> None:
    app, tags = env.ref("contact.menu_root"), env.ref("contact.menu_tags")
    with pytest.raises(ValidationError, match="below itself"):
        menus.apply({"set": {str(app.id): {"parent_id": tags.id}}})


def test_a_place_that_goes_round_later_is_not_used(env, menus) -> None:
    one = env["sys.menu"].create({"name": "One"})
    two = env["sys.menu"].create({"name": "Two"})
    menus.apply({"set": {str(one.id): {"parent_id": two.id}}})
    two.parent_id = one  # what a new version of a module may say
    places = {row["id"]: row["parent_id"] for row in menus.env["sys.menu"]._menu_rows()}
    assert (places[one.id], places[two.id]) == (None, one.id)


def test_only_the_studio_group(env) -> None:
    demo = env["studio.menu"].with_user(user(env, "base.group_user"))
    for call in (demo.load, lambda: demo.apply({})):
        with pytest.raises(AccessError):
            call()


def test_loading_the_menus_costs_one_more_query(env, menus) -> None:
    app = env.ref("contact.menu_root")
    menus.apply({"set": {str(app.id): {"name": "People"}}})
    model = menus.env["sys.menu"]
    model.load_menus()  # fills the caches of the user's groups
    before = env.cr.query_count
    model.with_context(without_customizations=True).load_menus()
    plain = env.cr.query_count - before
    with assert_query_count(menus.env, plain + 1):
        model.load_menus()
