# SPDX-License-Identifier: Apache-2.0
"""P22.5: calendars, pivots, charts and dashboards made in the client, for records that had
none, and what somebody with fewer rights sees of them."""

from __future__ import annotations

from typing import Any

import pytest

from modora.data import Ref, action
from modora.exceptions import ValidationError
from modora.orm import Environment
from modora.orm.commands import Command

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


@pytest.fixture
def studio(env):
    return env["studio.customization"].with_user(env.ref("base.user_admin"))


@pytest.fixture
def reader(env):
    """Somebody who may read contacts, and nothing of the settings."""
    return env["auth.user"].create({
        "name": "Reader", "login": "reader", "password": "a long secret",
        "group_ids": [Command.set([env.ref("base.group_user").id])],
    })  # fmt: skip


def shown(env: Environment, type_: str, view: Any = None, model: str = MODEL) -> Any:
    return env[model].get_views([[view, type_]])["views"][type_]["arch"]


def offered(type_: str, yes: bool | None = True) -> dict[str, Any]:
    return {"op": "change", "item": {"tag": type_}, "set": {"offered": yes}}


def test_a_calendar_for_records_that_had_none(env, studio, reader) -> None:
    actions = env["sys.action"].with_user(reader)
    before = actions.load_action("contact.action_contacts")["view_mode"].split(",")
    assert "calendar" not in before
    state = studio.apply(MODEL, "calendar", [
        {"op": "change", "item": {"tag": "calendar"},
         "set": {"date_start": "write_date", "color": "country_id"}},
        {"op": "add", "node": {"tag": "field", "attrs": {"name": "country_id", "filter": True}},
         "target": {"tag": "calendar"}, "position": "inside"},
        offered("calendar"),
    ])  # fmt: skip
    arch = shown(env(user=reader.id, su=False), "calendar")
    assert (arch["attrs"]["date_start"], arch["attrs"]["color"]) == ("write_date", "country_id")
    assert "offered" not in arch["attrs"]
    assert arch["children"][-1]["attrs"]["filter"] is True
    assert actions.load_action("contact.action_contacts")["view_mode"].split(",") == [
        *before, "calendar"
    ]  # fmt: skip
    # not where the screens are shown as the modules define them
    plain = actions.with_context(without_customizations=True)
    assert "calendar" not in plain.load_action("contact.action_contacts")["view_mode"]
    # a day that is gone from the model is refused, and nobody is offered it any more after undo
    with pytest.raises(ValidationError, match="does not fit"):
        studio.apply(MODEL, "calendar", [
            {"op": "change", "item": {"tag": "calendar"}, "set": {"date_start": "name"}}
        ], version=state["version"])  # fmt: skip
    studio.undo(MODEL, "calendar", state["version"])
    assert "calendar" not in actions.load_action("contact.action_contacts")["view_mode"]


def test_a_pivot_and_a_chart(env, studio) -> None:
    def field(name: str, **attrs: Any) -> dict[str, Any]:
        return {"tag": "field", "attrs": {"name": name, **attrs}}

    def add(type_: str, node: Any) -> dict[str, Any]:
        return {"op": "add", "node": node, "target": {"tag": type_}, "position": "inside"}

    first = [n["attrs"]["name"] for n in shown(env, "graph")["children"]]
    state = studio.apply(MODEL, "graph", [
        *({"op": "remove", "item": {"tag": "field", "name": name}} for name in first),
        add("graph", field("create_date", role="group", interval="quarter")),
        {"op": "change", "item": {"tag": "graph"}, "set": {"type": "line", "cumulative": True}},
    ])  # fmt: skip
    arch = shown(env, "graph")
    assert arch["attrs"] | {"type": "line", "cumulative": True} == arch["attrs"]
    assert [n["attrs"] for n in arch["children"]] == [
        {"name": "create_date", "role": "group", "interval": "quarter"}
    ]
    with pytest.raises(ValidationError):
        studio.apply(MODEL, "graph", [
            {"op": "change", "item": {"tag": "graph"}, "set": {"type": "snake"}}
        ], version=state["version"])  # fmt: skip
    studio.apply(MODEL, "pivot", [add("pivot", field("is_company", role="column")),
                                  offered("pivot")])  # fmt: skip
    assert shown(env, "pivot")["children"][-1]["attrs"]["role"] == "column"
    # any screen of the records offers it, one without a menu too
    assert env["sys.action"].load_action(f"model-{MODEL}")["view_mode"] == "list,form,pivot"


def dashboard(env: Environment) -> dict[str, Any]:
    """The action of a new dashboard, made with a menu."""
    menus = env["studio.menu"].with_user(env.ref("base.user_admin"))
    state = menus.apply({"add": [{"name": "Overview", "model": MODEL, "dashboard": True}]})
    menu = max((m for m in state["menus"] if m["name"] == "Overview"), key=lambda m: m["id"])
    opened = env["sys.menu"].browse(menu["id"]).action_id
    return {**env["sys.action"].load_action(opened.id), "menu": menu["id"]}


def test_a_dashboard_with_a_number_a_chart_and_a_list(env, studio, reader) -> None:
    made = dashboard(env)
    assert (made["view_mode"], made["res_model"]) == ("dashboard", MODEL)
    view = made["view_id"]
    assert [n["attrs"]["name"] for n in shown(env, "dashboard", view)["children"]] == ["records"]

    def add(node: Any) -> dict[str, Any]:
        return {"op": "add", "node": node, "target": {"tag": "dashboard"}, "position": "inside"}

    state = studio.apply(MODEL, "dashboard", [
        add({"tag": "kpi", "attrs": {"string": "Companies", "name": "companies",
                                     "domain": [["is_company", "=", True]],
                                     "rules": {"match": "all"}, "date": "create_date",
                                     "period": "year"}}),
        add({"tag": "tile", "attrs": {"name": "made", "string": "By month", "date": "create_date",
                                      "last": "12 months", "width": 2},
             "children": [{"tag": "graph", "children": [
                 {"tag": "field", "attrs": {"name": "create_date", "role": "group"}}]}]}),
        add({"tag": "tile", "attrs": {"name": "tags", "string": "Tags", "model": "contact.tag"},
             "children": [{"tag": "list", "children": [
                 {"tag": "field", "attrs": {"name": "name"}}]}]}),
        # what the reader may not open
        add({"tag": "kpi", "attrs": {"name": "rules", "string": "Rules",
                                     "model": "sys.access"}}),
    ], view_id=view)  # fmt: skip
    # what is in a tile is changed there
    state = studio.apply(MODEL, "dashboard", [
        {"op": "add", "node": {"tag": "field", "attrs": {"name": "color"}},
         "target": {"tag": "field", "name": "name", "in": "tile:tags/list"}, "position": "after"},
        {"op": "change", "item": {"tag": "graph", "in": "tile:made/graph"}, "set": {"type": "line"}},
    ], version=state["version"], view_id=view)  # fmt: skip

    mine = {n["attrs"]["name"]: n for n in shown(env, "dashboard", view)["children"]}
    assert list(mine) == ["records", "companies", "made", "tags", "rules"]
    assert "rules" not in mine["companies"]["attrs"]
    assert mine["tags"]["attrs"]["action"] == "model-contact.tag"  # a click lists the tags
    assert mine["made"]["children"][0]["attrs"]["type"] == "line"
    assert [n["attrs"]["name"] for n in mine["tags"]["children"][0]["children"]] == [
        "name", "color"
    ]  # fmt: skip

    theirs = env(user=reader.id, su=False)
    opened = theirs["sys.action"].load_action(made["id"])
    found = theirs[MODEL].get_views([[opened["view_id"], "dashboard"]])
    names = [n["attrs"]["name"] for n in found["views"]["dashboard"]["arch"]["children"]]
    assert names == ["records", "companies", "made", "tags"]
    assert "sys.access" not in found["models"]
    # the model has no other dashboard: the wrong filter of a tile is refused
    with pytest.raises(ValidationError):
        studio.apply(MODEL, "dashboard", [
            {"op": "change", "item": {"tag": "kpi", "name": "companies"},
             "set": {"domain": [["nothing", "=", 1]]}}
        ], version=state["version"], view_id=view)  # fmt: skip


def test_a_deleted_menu_takes_its_dashboard_along(env) -> None:
    made = dashboard(env)
    other = dashboard(env)
    assert other["view_id"] != made["view_id"]
    menus = env["studio.menu"].with_user(env.ref("base.user_admin"))
    menus.apply({"delete": [made["menu"]]})
    assert not env["sys.view"].browse(made["view_id"]).exists()
    assert not env["studio.customization"].search([("view_id", "=", made["view_id"])])
    assert env["sys.view"].browse(other["view_id"]).exists()


def test_an_action_names_a_view_of_its_own_records(env) -> None:
    view = env["sys.view"].search([("model", "=", MODEL), ("type", "=", "form")], limit=1)
    with pytest.raises(ValidationError, match="no list view"):
        env["sys.action"].create({
            "name": "Wrong", "type": "window", "res_model": MODEL, "view_id": view.id,
        })  # fmt: skip


def test_a_module_names_the_view_of_its_action() -> None:
    made = action("overview", "Overview", MODEL, views=("dashboard",), view="contact.overview")
    assert (made.values["view_id"], made.values["view_mode"]) == (
        Ref("contact.overview"), "dashboard"
    )  # fmt: skip
