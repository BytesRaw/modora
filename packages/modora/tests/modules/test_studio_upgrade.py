# SPDX-License-Identifier: Apache-2.0
"""P18.5: customized views when their modules change."""

from __future__ import annotations

from typing import Any

import pytest

MODELS = """
from modora import fields, models, ui, view


class Note(models.Model):
    _name = "notes.note"
    _description = "Note"

    name = fields.Char(required=True)
    body = fields.Text()
    state = fields.Char()

    @view(id="note_form", type="form")
    def _view_form(self):
        return ui.form(ui.sheet(ui.group(
            ui.field("name", placeholder="Title"), ui.field("body"), ui.field("state"),
            name="main")))
"""
ACCESS = "id,name,model,group_id,operations\naccess_note,Notes,notes.note,base.group_user,crud\n"


@pytest.fixture
def notes(write_addon):
    def write(models: str = MODELS) -> Any:
        return write_addon(
            "notes",
            {"depends": ["base"], "data": ["security/sys.access.csv"]},
            {"__init__.py": "from . import models\n", "models.py": models,
             "security/sys.access.csv": ACCESS},
        )  # fmt: skip

    write()
    return write


def arch(env: Any) -> Any:
    return env["notes.note"].get_views([[None, "form"]])["views"]["form"]["arch"]


def labels(env: Any) -> list[Any]:
    group = arch(env)["children"][0]["children"][0]
    return [(c["attrs"]["name"], c["attrs"].get("string")) for c in group["children"]]


def item(name: str) -> dict[str, str]:
    return {"tag": "field", "name": name}


def test_an_upgrade_that_removes_a_customized_field(make_loader, notes) -> None:
    loader = make_loader()
    loader.init()
    registry = loader.install(["notes", "studio"])
    changes = [
        {"op": "change", "item": item("body"), "set": {"string": "Text"}},
        {"op": "change", "item": item("name"), "set": {"string": "Title"}},
        {"op": "move", "item": item("state"), "target": item("name"), "position": "before"},
    ]
    with registry.environment() as env:
        env["studio.customization"].apply("notes.note", "form", changes)
        assert labels(env) == [("state", None), ("name", "Title"), ("body", "Text")]

    # `body` goes: the upgrade succeeds, and the rest of the changes stay
    notes(MODELS.replace("    body = fields.Text()\n", "").replace(' ui.field("body"),', ""))
    registry = loader.upgrade(["notes"])
    with registry.environment() as env:
        assert labels(env) == [("state", None), ("name", "Title")]
        row = env["studio.customization"].search([])
        assert (row.state, row.broken[0]["change"]) == ("partly", "change field body")
        told = env["mail.inbox"].search([("res_model", "=", "studio.customization")])
        assert told
        count = len(told)
        defined = env.ref("notes.note_form").arch
        plain = env(context={**env.context, "without_customizations": True})
        original = arch(plain)
        # what is off neither stops further changes nor is lost by them
        studio = env["studio.customization"]
        state = studio.apply(
            "notes.note", "form", [{"op": "change", "item": item("name"), "set": {"help": "Short"}}],
            studio.load("notes.note", "form")["version"],
        )  # fmt: skip
        assert [b["change"] for b in state["broken"]] == ["change field body"]
        assert labels(env) == [("state", None), ("name", "Title")]
    registry = loader.upgrade(["notes"])  # told once
    with registry.environment() as env:
        assert env["mail.inbox"].search_count([("res_model", "=", "studio.customization")]) == count

    # it returns with the field it was about
    notes()
    registry = loader.upgrade(["notes"])
    with registry.environment() as env:
        assert labels(env) == [("state", None), ("name", "Title"), ("body", "Text")]
        assert env["studio.customization"].search([]).state == "on"

    notes(MODELS.replace("    body = fields.Text()\n", "").replace(' ui.field("body"),', ""))
    registry = loader.upgrade(["notes"])
    with registry.environment() as env:
        studio = env["studio.customization"]
        studio.reset("notes.note", "form", studio.load("notes.note", "form")["version"])
        assert arch(env) == original
        assert env.ref("notes.note_form").arch == defined

    # without the studio every screen is the modules' own
    registry = loader.uninstall(["studio"])
    with registry.environment() as env:
        assert env["sys.view"].search_count([("custom", "=", True)]) == 0
        assert arch(env) == original


def put(tag: str, name: str, **attrs: Any) -> dict[str, Any]:
    holder = "header" if tag == "button" else "stat_buttons"
    return {"op": "add", "node": {"tag": tag, "attrs": {"name": name, **attrs}},
            "target": {"tag": holder}, "position": "inside"}  # fmt: skip


def buttons(env: Any) -> dict[str, str]:
    """The buttons of the form with the actions they run."""
    found = {}

    def walk(node: Any) -> None:
        if node["tag"] in ("button", "stat_button"):
            found[node["attrs"]["string"]] = node["attrs"]["action"]
        for child in node["children"]:
            walk(child)

    walk(arch(env))
    return found


def test_buttons_and_counters_survive_an_upgrade(make_loader, notes) -> None:
    with_link = MODELS.replace(
        "    state = fields.Char()\n",
        """    state = fields.Char()
    parent_id = fields.Many2one("notes.note")
""",
    )
    notes(with_link)
    loader = make_loader()
    loader.init()
    registry = loader.install(["notes", "studio"])
    done = {"kind": "run", "steps": [{"kind": "set_values", "values": {"state": "done"}}]}
    below = {"kind": "open", "model": "notes.note", "link": "parent_id"}
    with registry.environment() as env:
        admins = env.ref("base.group_admin").id
        env["studio.customization"].apply("notes.note", "form", [
            put("button", "studio_button_1", string="Mark as reviewed", does=done, groups=[admins]),
            put("stat_button", "studio_stat_button_1", string="Below", does=below),
        ])  # fmt: skip
        before = buttons(env)
    assert list(before) == ["Mark as reviewed", "Below"]

    # the module's own form changes; the buttons and their very actions stay
    notes(with_link.replace('placeholder="Title"', 'placeholder="What is it about?"'))
    registry = loader.upgrade(["notes"])
    with registry.environment() as env:
        assert buttons(env) == before
        note = env["notes.note"].create({"name": "One"})
        env["notes.note"].create({"name": "Two", "parent_id": note.id})
        action = env["sys.action"].browse(int(before["Mark as reviewed"].removeprefix("action-")))
        assert action.group_ids.ids == [admins]
        assert (action.run(note.ids)["count"], note.state) == (1, "done")
        assert env["sys.action"].count_related([before["Below"]], note.id) == {before["Below"]: 1}

    # the link goes, and with it the counter; the button stays
    notes()
    registry = loader.upgrade(["notes"])
    with registry.environment() as env:
        assert buttons(env) == {"Mark as reviewed": before["Mark as reviewed"]}
        assert env["studio.customization"].search([]).broken[0]["change"] == "add stat_button Below"
    registry = loader.uninstall(["studio"])
    with registry.environment() as env:
        assert buttons(env) == {}
        assert not env["sys.action"].search([("name", "in", ["Mark as reviewed", "Below"])])


def test_lines_survive_an_upgrade(make_loader, notes) -> None:
    lines = MODELS.replace("    state = fields.Char()\n", """    state = fields.Char()
    parent_id = fields.Many2one("notes.note")
    line_ids = fields.One2many("notes.note", "parent_id", string="Lines")

    @view(id="note_list", type="list")
    def _view_list(self):
        return ui.list(ui.field("name"), ui.field("state"))
""").replace('name="main")', 'name="main"), ui.field("line_ids")')  # fmt: skip
    notes(lines)
    loader = make_loader()
    loader.init()
    registry = loader.install(["notes", "studio"])

    def at(name: str) -> dict[str, str]:
        return {**item(name), "in": "line_ids/list"}

    def columns(env: Any) -> list[Any]:
        field = arch(env)["children"][0]["children"][1]
        return [(c["attrs"]["name"], bool(c["attrs"].get("invisible")))
                for c in field["children"][0]["children"]]  # fmt: skip

    with registry.environment() as env:
        env["studio.customization"].apply("notes.note", "form", [
            {"op": "own", "item": item("line_ids"), "type": "list"},
            {"op": "add", "node": {"tag": "field", "attrs": {"name": "body"}},
             "target": at("name"), "position": "after"},
            {"op": "change", "item": at("state"),
             "set": {"invisible": {"when": [["name", "=", "x"]]}}},
        ])  # fmt: skip
        assert columns(env) == [("name", False), ("body", False), ("state", True)]

    # the module's own list of these lines gets a column: so does the one made from it
    notes(lines.replace('ui.field("name"), ui.field("state"))',
                        'ui.field("parent_id"), ui.field("name"), ui.field("state"))'))  # fmt: skip
    registry = loader.upgrade(["notes"])
    with registry.environment() as env:
        changed = [("parent_id", False), ("name", False), ("body", False), ("state", True)]
        assert columns(env) == changed
        assert env["studio.customization"].search([]).state == "on"


def test_dates_tiles_and_offers_survive_an_upgrade(make_loader, notes) -> None:
    with_dates = MODELS.replace("    state = fields.Char()\n", """    state = fields.Char()
    due = fields.Date()
    size = fields.Integer()
""")  # fmt: skip
    notes(with_dates)
    loader = make_loader()
    loader.init()
    registry = loader.install(["notes", "studio"])

    def seen(env: Any) -> tuple[Any, list[str], str]:
        action = env["sys.menu"].search([("name", "=", "Overview")]).action_id
        views = env["notes.note"].get_views([[action.view_id.id, "dashboard"], [None, "calendar"]])
        tiles = [n["attrs"]["name"] for n in views["views"]["dashboard"]["arch"]["children"]]
        modes = env["sys.action"].load_action("model-notes.note")["view_mode"]
        return views["views"]["calendar"]["arch"]["attrs"]["date_start"], tiles, modes

    top = {"target": {"tag": "dashboard"}, "position": "inside"}
    with registry.environment() as env:
        studio = env["studio.customization"]
        studio.apply("notes.note", "calendar", [
            {"op": "change", "item": {"tag": "calendar"},
             "set": {"date_start": "write_date", "offered": True}},
            {"op": "add", "node": {"tag": "field", "attrs": {"name": "state"}},
             "target": {"tag": "calendar"}, "position": "inside"},
        ])  # fmt: skip
        env["studio.menu"].apply(
            {"add": [{"name": "Overview", "model": "notes.note", "dashboard": True}]}
        )
        action = env["sys.menu"].search([("name", "=", "Overview")]).action_id
        studio.apply("notes.note", "dashboard", [
            {"op": "add", "node": {"tag": "kpi", "attrs": {
                "name": "size", "string": "Size", "measure": "size"}}, **top},
            {"op": "add", "node": {"tag": "kpi", "attrs": {
                "name": "late", "string": "Late", "date": "due"}}, **top},
        ], view_id=action.view_id.id)  # fmt: skip
        before = seen(env)
        assert before == ("write_date", ["records", "size", "late"], "list,form,calendar")
    registry = loader.upgrade(["notes"])
    with registry.environment() as env:
        assert seen(env) == before
    # the number is gone from the module: its tile is off, the others stay
    notes(with_dates.replace("    size = fields.Integer()\n", ""))
    registry = loader.upgrade(["notes"])
    with registry.environment() as env:
        assert seen(env) == ("write_date", ["records", "late"], "list,form,calendar")
    notes(with_dates)
    registry = loader.upgrade(["notes"])
    with registry.environment() as env:
        assert seen(env) == before
    registry = loader.uninstall(["studio"])
    with registry.environment() as env:
        assert not env["sys.menu"].search([("name", "=", "Overview")])
        assert not env["sys.view"].search([("name", "like", "studio.")])
        assert env["sys.action"].load_action("model-notes.note")["view_mode"] == "list,form"


def test_uninstalling_the_studio_or_the_module(make_loader, notes) -> None:
    loader = make_loader()
    loader.init()
    registry = loader.install(["notes", "studio"])
    with registry.environment() as env:
        env["studio.customization"].apply(
            "notes.note", "form", [{"op": "remove", "item": item("state")}]
        )
    registry = loader.uninstall(["studio"])
    with registry.environment() as env:
        assert [name for name, _ in labels(env)] == ["name", "body", "state"]
    registry = loader.install(["studio"])
    with registry.environment() as env:
        env["studio.customization"].apply(
            "notes.note", "form", [{"op": "remove", "item": item("state")}]
        )
    registry = loader.uninstall(["notes"])
    with registry.environment() as env:
        assert env["studio.customization"].search_count([]) == 0
        assert env["sys.view"].search_count([("custom", "=", True)]) == 0


MENUS = """# SPDX-License-Identifier: Apache-2.0
from modora.data import action, menu

RECORDS = [
    action("action_notes", "Notes", "notes.note"),
    menu("menu_root", "NAME", sequence=50),
    menu("menu_notes", "All notes", parent="menu_root", action="action_notes", sequence=10),
]
"""
VIEWS = """
    @view(id="note_list", type="list")
    def _view_list(self):
        return ui.list(ui.field("name"), ui.field("state"))

    @view(id="note_kanban", type="kanban")
    def _view_kanban(self):
        return ui.kanban(ui.div(ui.field("name")))

    @view(id="note_search", type="search")
    def _view_search(self):
        return ui.search(ui.field("name"), ui.group_by("state"))
"""


def test_lists_boards_searches_and_menus_survive_an_upgrade(make_loader, write_addon) -> None:
    def write(models: str, name: str) -> None:
        write_addon(
            "notes",
            {"depends": ["base"], "data": ["security/sys.access.csv", "data/menus.py"]},
            {"__init__.py": "from . import models\n", "models.py": models,
             "security/sys.access.csv": ACCESS, "data/menus.py": MENUS.replace("NAME", name)},
        )  # fmt: skip

    write(MODELS + VIEWS, "Notes")
    loader = make_loader()
    loader.init()
    registry = loader.install(["notes", "studio"])
    body = {"tag": "field", "attrs": {"name": "body"}}
    with registry.environment() as env:
        studio = env["studio.customization"]
        studio.apply("notes.note", "list", [
            {"op": "add", "node": body, "target": item("name"), "position": "before"},
            {"op": "change", "item": {"tag": "list"}, "set": {"default_order": "state"}},
        ])  # fmt: skip
        studio.apply("notes.note", "kanban", [
            {"op": "add", "node": body, "target": item("name"), "position": "after"}])  # fmt: skip
        studio.apply("notes.note", "search", [
            {"op": "add", "node": {"tag": "filter", "attrs": {"string": "Open", "domain":
             [["state", "=", "open"]]}}, "target": {"tag": "search"}, "position": "inside"},
            {"op": "remove", "item": {"tag": "group_by", "name": "group_by_state"}},
        ])  # fmt: skip
        root, notes = env.ref("notes.menu_root"), env.ref("notes.menu_notes")
        env["studio.menu"].apply({
            "set": {str(root.id): {"name": "Memos"}, str(notes.id): {"sequence": 99}},
            "add": [{"name": "Open ones", "parent_id": root.id, "model": "notes.note",
                     "domain": [["state", "=", "open"]]}],
        })  # fmt: skip

    def seen(env: Any) -> Any:
        kinds = ("list", "kanban", "search")
        views = env["notes.note"].get_views([[None, kind] for kind in kinds])["views"]
        root = next(m for m in env["sys.menu"].load_menus() if m["name"] in ("Memos", "Writing"))
        return [views[kind]["arch"] for kind in kinds], root["name"], [
            menu["name"] for menu in root["children"]]  # fmt: skip

    with registry.environment() as env:
        before = seen(env)
    assert before[1:] == ("Memos", ["Open ones", "All notes"])
    assert [n["attrs"]["name"] for n in before[0][0]["children"]] == ["body", "name", "state"]

    # the module's new version renames its menu and labels a column
    write((MODELS + VIEWS).replace('ui.list(ui.field("name")',
                                   'ui.list(ui.field("name", string="Title")'), "Writing")  # fmt: skip
    registry = loader.upgrade(["notes"])
    with registry.environment() as env:
        after = seen(env)
        assert env.ref("notes.menu_root").name == "Writing"
        after[0][0]["children"][1]["attrs"].pop("string")
        assert after == before
