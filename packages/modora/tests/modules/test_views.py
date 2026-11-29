# SPDX-License-Identifier: Apache-2.0
"""P6.3: views stored as sys.view rows by the loader, combined and cached on read."""

from __future__ import annotations

import pytest

from modora.modules import ModuleError
from modora.views import ViewError

NOTES_MODELS = """
from modora import fields, models, ui, view


class Note(models.Model):
    _name = "notes.note"
    _description = "Note"

    name = fields.Char(required=True)
    body = fields.Text()
    state = fields.Selection([("draft", "Draft"), ("done", "Done")], default="draft")
    secret = fields.Char(groups="base.group_admin")
    tag_ids = fields.Many2many("notes.tag")

    def action_done(self):
        self.state = "done"

    @view(id="note_form", type="form")
    def _view_form(self):
        return ui.form(
            ui.sheet(
                ui.group(ui.field("name", readonly="state == 'done'"), ui.field("secret"),
                         name="main"),
                ui.field("tag_ids", ui.list(ui.field("name"))),
            )
        )

    @view(id="note_list", type="list")
    def _view_list(self):
        return ui.list(ui.field("name"), ui.field("state"))

    VERSION = 1


class Tag(models.Model):
    _name = "notes.tag"
    _description = "Tag"

    name = fields.Char(required=True)
    color = fields.Integer(groups="base.group_admin")
"""

EXTRA_MODELS = """
from modora import fields, models, ui, view


class Note(models.Model):
    _inherit = "notes.note"

    priority = fields.Integer()

    @view(id="note_form_extra", inherit_id="notes.note_form")
    def _view_form_extra(self):
        return ui.inherit(
            ui.after(ui.field("name"), ui.field("priority", invisible="not body")),
            ui.attributes(ui.field("tag_ids"), context="{'default_name': name}"),
        )
"""

ACCESS = (
    "id,name,model,group_id,operations\n"
    "access_note,Notes,notes.note,base.group_user,crud\n"
    "access_tag,Tags,notes.tag,base.group_user,crud\n"
)


@pytest.fixture
def notes(write_addon):
    def write(models: str = NOTES_MODELS):
        return write_addon(
            "notes",
            {"depends": ["base"], "data": ["security/sys.access.csv"]},
            {"__init__.py": "from . import models\n", "models.py": models,
             "security/sys.access.csv": ACCESS},
        )  # fmt: skip

    write()
    return write


@pytest.fixture
def extra(write_addon):
    def write(models: str = EXTRA_MODELS):
        return write_addon(
            "notes_extra",
            {"depends": ["notes"]},
            {"__init__.py": "from . import models\n", "models.py": models},
        )

    write()
    return write


def form_names(views: dict) -> list:
    arch = views["views"]["form"]["arch"]

    def walk(node):
        yield node["attrs"].get("name", node["tag"])
        for child in node["children"]:
            yield from walk(child)

    return list(walk(arch))


def test_install_combine_upgrade_uninstall(make_loader, notes, extra):
    loader = make_loader()
    loader.init()
    registry = loader.install(["notes"])
    with registry.environment() as env:
        form = env.ref("notes.note_form")
        assert (form.model, form.type, form.mode, form.name) == (
            "notes.note", "form", "primary", "notes.note_form",
        )  # fmt: skip
        result = env["notes.note"].get_views([[None, "form"], ["notes.note_list", "list"]])
        assert result["views"]["form"]["id"] == form.id
        assert result["views"]["list"]["id"] == env.ref("notes.note_list").id
        name = result["views"]["form"]["arch"]["children"][0]["children"][0]["children"][0]
        assert name["attrs"] == {
            "name": "name",
            "readonly": {"op": "==", "args": [{"var": "state"}, {"lit": "done"}]},
        }
        assert set(result["models"]) == {"notes.note", "notes.tag"}
        assert result["views"]["list"]["arch"]["tag"] == "list"
        assert env["notes.note"].get_views([[None, "kanban"]])["views"]["kanban"]["id"] is None

    registry = loader.install(["notes_extra"])
    with registry.environment() as env:
        views = env["notes.note"].get_views([[None, "form"]])
        assert form_names(views) == [
            "form", "sheet", "main", "name", "priority", "secret", "tag_ids", "list", "name",
        ]  # fmt: skip
        tags = views["views"]["form"]["arch"]["children"][0]["children"][1]
        assert tags["attrs"]["context"] == {
            "op": "dict", "keys": ["default_name"], "args": [{"var": "name"}],
        }  # fmt: skip
        # fields the user may not read are left out, in subviews too
        demo = env["auth.user"].create({"name": "Reader", "login": "reader"})
        as_user = env["notes.note"].with_user(demo.id).get_views([[None, "form"]])
        assert "secret" not in form_names(as_user)
        assert "color" not in as_user["models"]["notes.tag"]["fields"]

    # upgrading a module rewrites its views and deletes the ones it no longer defines
    notes(NOTES_MODELS.replace('ui.field("state"))', 'ui.field("body"))').replace(
        '    @view(id="note_list"', '    @view(id="note_list_v2"'))  # fmt: skip
    registry = loader.upgrade(["notes"])
    with registry.environment() as env:
        assert not env.ref("notes.note_list", raise_if_not_found=False)
        listing = env["notes.note"].get_views([[None, "list"]])["views"]["list"]
        assert listing["id"] == env.ref("notes.note_list_v2").id
        assert [c["attrs"]["name"] for c in listing["arch"]["children"]] == ["name", "body"]

    registry = loader.uninstall(["notes_extra"])
    with registry.environment() as env:
        assert "priority" not in form_names(env["notes.note"].get_views([[None, "form"]]))
        assert env["sys.view"].search_count([("name", "=like", "notes_extra.%")]) == 0
    registry = loader.uninstall(["notes"])
    with registry.environment() as env:
        assert env["sys.view"].search_count([("model", "=", "notes.note")]) == 0


def test_broken_extension_fails_install(make_loader, notes, extra):
    extra(EXTRA_MODELS.replace('ui.field("priority", invisible="not body")', 'ui.field("nope")'))
    loader = make_loader()
    loader.init()
    loader.install(["notes"])
    with pytest.raises((ModuleError, ViewError), match=r"notes\.note_form: .*has no field 'nope'"
                       r" \(after the changes of notes_extra\.note_form_extra\)"):  # fmt: skip
        loader.install(["notes_extra"])
    assert "notes_extra" not in loader.installed()


def test_cache_and_errors(make_loader, notes):
    loader = make_loader()
    loader.init()
    registry = loader.install(["notes"])
    with registry.environment() as env:
        notes_model = env["notes.note"]
        first = notes_model.get_views([[None, "form"]])
        assert notes_model.get_views([[None, "form"]]) == first
        assert any(key[0] == "notes.note" for key in registry.cache["views"])
        env.ref("notes.note_form").write({"priority": 20})  # any change empties the cache
        assert "views" not in registry.cache
        with pytest.raises(ValueError, match="not a primary list view"):
            notes_model.get_views([["notes.note_form", "list"]])
        with pytest.raises(ValueError, match="a view id is"):
            notes_model.get_views([[1.5, "form"]])
