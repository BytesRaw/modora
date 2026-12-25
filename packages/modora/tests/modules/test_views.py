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


BOOKS_MODELS = """
from modora import fields, models, ui, view


class Shelf(models.Model):
    _name = "books.shelf"
    _description = "Shelf"

    name = fields.Char()
    book_ids = fields.One2many("books.book", "shelf_id")
    old_ids = fields.One2many("books.book", "old_id")
    paper_ids = fields.One2many("books.paper", "shelf_id")
    more_ids = fields.One2many("books.paper", "more_id")

    @view(id="shelf_form", type="form")
    def _view_form(self):
        return ui.form(ui.sheet(
            ui.field("name"),
            SHOWN
        ))


class Book(models.Model):
    _name = "books.book"
    _description = "Book"

    name = fields.Char()
    pages = fields.Integer()
    shelf_id = fields.Many2one("books.shelf")
    old_id = fields.Many2one("books.shelf")
    paper_ids = fields.One2many("books.paper", "book_id")

    @view(id="book_list", type="list")
    def _view_list(self):
        return ui.list(ui.field("name"))

    @view(id="book_form", type="form")
    def _view_form(self):
        return ui.form(ui.field("name"), ui.field("paper_ids"))


class Paper(models.Model):
    _name = "books.paper"
    _description = "Paper"

    name = fields.Char()
    secret = fields.Char(groups="base.group_admin")
    shelf_id = fields.Many2one("books.shelf")
    more_id = fields.Many2one("books.shelf")
    book_id = fields.Many2one("books.book")
"""

LISTS_MODELS = """
from modora import models, ui, view


class Book(models.Model):
    _inherit = "books.book"

    @view(id="book_pages", type="list", priority=50)
    def _view_pages(self):
        return ui.list(ui.field("name"), ui.field("pages"))
"""


@pytest.fixture
def books(write_addon):
    def write(shown: str):
        return write_addon(
            "books",
            {"depends": ["base"], "data": ["security/sys.access.csv"]},
            {
                "__init__.py": "from . import models",
                "models/__init__.py": "from . import book",
                "models/book.py": BOOKS_MODELS.replace("SHOWN", shown),
                "security/sys.access.csv": (
                    "id,name,model,group_id,operations\n"
                    "a,A,books.shelf,base.group_user,crud\n"
                    "b,B,books.book,base.group_user,crud\n"
                    "c,C,books.paper,base.group_user,crud\n"
                ),
            },
        )

    return write


@pytest.fixture
def lists(write_addon):
    return write_addon(
        "lists",
        {"depends": ["books"]},
        {
            "__init__.py": "from . import models",
            "models/__init__.py": "from . import book",
            "models/book.py": LISTS_MODELS,
        },
    )


def described(env, view_type="form"):
    return env["books.shelf"].get_views([[None, view_type]])


def field_node(result, name):
    sheet = result["views"]["form"]["arch"]["children"][0]
    return next(node for node in sheet["children"] if node["attrs"].get("name") == name)


def columns(view):
    return [node["attrs"]["name"] for node in view["arch"]["children"]]


def test_views_of_lines(make_loader, books, lists):
    shown = """
            ui.field("book_ids", ui.list(ui.field("pages")),
                     views={"list": "books.book_list", "form": "books.book_form"}),
            ui.field("paper_ids", mode="kanban,list"),
"""
    books(shown)
    loader = make_loader()
    loader.init()
    registry = loader.install(["books", "lists"])
    with registry.environment() as env:
        user = env.ref("base.user_admin")
        result = described(env(user=user.id))
        # in place wins over a name, a name over the default; a paper has no form of its own
        books_ = field_node(result, "book_ids")
        assert [child["tag"] for child in books_["children"]] == ["list"]
        assert books_["attrs"]["views"] == {"form": "books.book_form"}
        papers = field_node(result, "paper_ids")
        assert papers["attrs"]["views"] == {
            "kanban": "books.paper/kanban",
            "list": "books.paper/list",
            "form": "books.paper/form",
        }
        assert set(result["subviews"]) == {
            "books.book_form", "books.paper/kanban", "books.paper/list"
        }  # fmt: skip
        assert columns(result["subviews"]["books.paper/list"])[0] == "name"
        assert set(result["models"]) == {"books.shelf", "books.book", "books.paper"}
        # the lines of a line's form have their views too
        inner = result["subviews"]["books.book_form"]["arch"]["children"][1]
        assert inner["attrs"]["views"]["list"] == "books.paper/list"

        # an extension of a view applies wherever the view is used
        env["sys.view"].create(
            {"name": "test.more", "model": "books.book", "type": "form", "mode": "extension",
             "inherit_id": env.ref("books.book_form").id,
             "arch": {"tag": "inherit", "attrs": {}, "children": [
                 {"tag": "xpath", "attrs": {"expr": "//field[@name='name'][not(ancestor::field)]",
                                            "position": "after"},
                  "children": [{"tag": "field", "attrs": {"name": "pages"}, "children": []}]}]}}
        )  # fmt: skip
        assert "pages" in columns(described(env)["subviews"]["books.book_form"])


def test_queries_do_not_grow_with_subviews(make_loader, books, lists):
    few = 'ui.field("book_ids", views={"list": "books.book_list"}), ui.field("paper_ids"),'
    many = """
            ui.field("book_ids", views={"list": "books.book_list"}),
            ui.field("old_ids", views={"list": "books.book_list", "form": "books.book_form"}),
            ui.field("paper_ids", mode="list,kanban"), ui.field("more_ids", mode="kanban"),
"""
    counts = []
    books(few)
    loader = make_loader()
    loader.init()
    for shown in (few, many):
        books(shown)
        registry = (loader.upgrade if counts else loader.install)(["books"])
        with registry.environment() as env:
            user = env(user=env.ref("base.user_admin").id)
            described(user)  # access rights and custom fields are known after this
            env.registry.cache.pop("views")
            before = env.cr.query_count
            described(user)
            counts.append(env.cr.query_count - before)
            before = env.cr.query_count
            described(user)
            counts.append(env.cr.query_count - before)
    assert counts[0] == counts[2]
    assert counts[1] == counts[3]


def test_a_named_view_must_exist_and_may_go(make_loader, books, lists):
    named = 'ui.field("book_ids", views={"list": "lists.book_pages"}),'
    books(named)
    loader = make_loader()
    loader.init()
    match = (
        r"books\.shelf_form: form > sheet > field\[book_ids\]: "
        r"views: there is no view lists\.book_pages"
    )
    with pytest.raises(ViewError, match=match):
        loader.install(["books"])
    registry = loader.install(["books", "lists"])
    with registry.environment() as env:
        assert columns(described(env)["subviews"]["lists.book_pages"]) == ["name", "pages"]
    registry = loader.uninstall(["lists"])
    with registry.environment() as env:
        assert columns(described(env)["subviews"]["lists.book_pages"]) == ["name"]
