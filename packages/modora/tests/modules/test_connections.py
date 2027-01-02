# SPDX-License-Identifier: Apache-2.0
"""Connections (ARCHITECTURE §5.11): modules that join two apps, switched off and on again
without losing what they made."""

from __future__ import annotations

import threading

import pytest
import sqlalchemy as sa

from modora.modules import Loader, ModuleError
from modora.modules.archive import dump, load
from modora.modules.manifest import ManifestError

PARTY = """
from modora import fields, models, ui, view


class Party(models.Model):
    _name = "{name}.item"

    name = fields.Char(required=True)
    size = fields.Integer(default=1)

    def text(self):
        return self.name

    @view(id="item_form", type="form")
    def _view_form(self):
        return ui.form(ui.sheet(ui.field("name")))
"""
JOIN = """
from modora import fields, models, ui, view

CALLS = []


def switched_on(env):
    CALLS.append(env["left.item"].search_count([]))


class LeftJoined(models.Model):
    _inherit = "left.item"

    right_id = fields.Many2one("right.item", ondelete="set null", index=True)
    many_ids = fields.Many2many("right.item", relation="join_many")
    wins = fields.Boolean(default=True)
    rank = fields.Integer(required=True, default=7)
{more}
    _rank_positive = models.Constraint("rank > 0", "Ranks are positive.")

    def text(self):
        return super().text() + " joined"

    @view(id="left_form_join", inherit_id="left.item_form")
    def _view_form_join(self):
        return ui.inherit(ui.after(ui.field("name"), ui.field("right_id")))


class JoinNote(models.Model):
    _name = "join.note"

    name = fields.Char(required=True)
    left_id = fields.Many2one("left.item", ondelete="cascade")
"""
DATA = """
from modora.data import action, menu, record

RECORDS = [
    action("action_notes", "Notes", "join.note", path="join-notes"),
    menu("menu_notes", "Notes", action="action_notes"),
    record("note", "join.note", name="Made by the connection"),
]
"""
SENTENCE = "Items on the left know those on the right."


@pytest.fixture
def loader(make_loader, write_addon) -> Loader:
    for name in ("left", "right"):
        write_addon(name, {"application": True, "depends": ["base"]},
                    {"__init__.py": PARTY.format(name=name)})  # fmt: skip
    write_join(write_addon)
    loader = make_loader()
    loader.init()
    return loader


def write_join(write_addon, version: str = "0.1.0", more: str = "", files=None):
    write_addon(
        "join",
        {"depends": ["left", "right"], "version": version, "data": ["data/join.py"],
         "connects": SENTENCE, "switched_on": "switched_on"},
        {"__init__.py": JOIN.replace("{more}", more), "data/join.py": DATA, **(files or {})},
    )  # fmt: skip


def shown(env) -> tuple[bool, bool, bool]:
    """Whether the form has the field, the menu is there and its action opens."""
    arch = str(env["left.item"].get_views([[None, "form"]])["views"]["form"]["arch"])
    menus = str(env["sys.menu"].load_menus())
    actions = env["sys.action"].search_count([("path", "=", "join-notes")])
    return "right_id" in arch, "join-notes" in menus or "Notes" in menus, bool(actions)


def test_off_and_on_again_loses_nothing(loader, column_names, table_names):
    with loader.install(["join"]).environment() as env:
        right = env["right.item"].create({"name": "R"})
        left = env["left.item"].create(
            {"name": "L", "right_id": right.id, "many_ids": [("link", right.id, 0)], "rank": 3,
             "wins": False}
        )  # fmt: skip
        env["join.note"].create({"name": "Mine", "left_id": left.id})
        assert left.text() == "L joined" and shown(env) == (True, True, True)
        ids = left.id, right.id
        env.cr.commit()

    registry = loader.switch_off(["join"])
    assert registry.modules == ("base", "left", "right", "web")
    assert loader.installed()["join"].off
    assert "right_id" in column_names("left_item") and "join_many" in table_names()
    with registry.environment() as env:
        left = env["left.item"].browse(ids[0])
        assert left.text() == "L" and shown(env) == (False, False, False)
        assert "right_id" not in env["left.item"]._fields and "join.note" not in env.registry
        env["left.item"].create({"name": "Meanwhile"})  # its required column may stay empty
        left.name = "Changed"
        module = env["sys.module"].search([("name", "=", "join")])
        assert (module.state, module.is_on, module.is_possible) == ("off", False, True)
        env.cr.commit()

    with loader.install(["join"]).environment() as env:
        left = env["left.item"].browse(ids[0])
        assert (left.name, left.right_id.id, left.rank, left.wins) == ("Changed", ids[1], 3, False)
        assert left.many_ids.ids == [ids[1]] and left.text() == "Changed joined"
        assert shown(env) == (True, True, True)
        assert env["join.note"].search([], order="id").mapped("name") == [
            "Made by the connection", "Mine"]  # fmt: skip
        later = env["left.item"].search([("name", "=", "Meanwhile")])
        assert later.wins and later.rank == 7  # what it would have been made with
        assert not env["sys.module"].search([("name", "=", "join")]).off_since
    import modora.addons.join as join  # type: ignore[import-not-found]

    assert join.CALLS == [2]


def test_what_was_archived_by_hand_stays_so(loader):
    with loader.install(["join"]).environment() as env:
        env.ref("join.menu_notes").active = False
        env.cr.commit()
    loader.switch_off(["join"])
    with loader.install(["join"]).environment() as env:
        assert shown(env) == (True, False, True)


def test_an_upgrade_while_it_is_off(loader, make_loader, write_addon, column_names):
    with loader.install(["join"]).environment() as env:
        env["left.item"].create({"name": "L", "rank": 5})
        env.cr.commit()
    loader.switch_off(["join"])
    write_join(
        write_addon, "0.2.0", '    grade = fields.Integer(related="rank", store=True)\n',
        {"migrations/0.2.0/post_note.py": """
            def migrate(env, version):
                env["join.note"].create({"name": f"from {version}"})
            """},
    )  # fmt: skip
    newer = make_loader()
    registry = newer.upgrade()
    row = newer.installed()["join"]
    assert row.off and row.version == "0.2.0" and "join" not in registry.modules
    assert {"rank", "right_id", "grade"} <= column_names("left_item")
    with registry.environment() as env:
        assert shown(env) == (False, False, False)
    # another operation on other modules changes nothing either
    newer.upgrade(["left"])
    with newer.install(["join"]).environment() as env:
        assert env["left.item"].search([]).rank == 5 and shown(env) == (True, True, True)
        assert env["join.note"].search_count([("name", "=", "from 0.1.0")]) == 1


def test_a_dump_has_what_is_off(loader, other_loader, addons_dir, tmp_path):
    with loader.install(["join"]).environment() as env:
        env["left.item"].create({"name": "L", "rank": 5})
        env.cr.commit()
    with loader.switch_off(["join"]).environment() as env:
        env["left.item"].create({"name": "Later"})
        env.cr.commit()
    dump(loader, tmp_path / "copy.zip")
    copy = other_loader(addons_dir)
    with load(copy, tmp_path / "copy.zip").environment() as env:
        assert "join.note" not in env.registry and shown(env) == (False, False, False)
    with copy.install(["join"]).environment() as env:
        assert env["left.item"].search([("name", "=", "L")]).rank == 5
        assert env["join.note"].search_count([]) == 1


def test_uninstalling_an_app_takes_the_connection_along(loader, column_names, table_names):
    loader.install(["join"])
    loader.switch_off(["join"])
    registry = loader.uninstall(["right"])
    assert registry.modules == ("base", "left", "web") and "join" not in loader.installed()
    assert "right_id" not in column_names("left_item") and "join_note" not in table_names()
    with registry.environment() as env:
        module = env["sys.module"].search([("name", "=", "join")])
        assert module.state == "uninstalled" and not module.is_possible
        assert env["sys.external_id"].search_count([("module", "=", "join")]) == 0


def test_only_connections_are_switched_off(loader, write_addon, make_loader):
    loader.install(["left", "right"])
    with pytest.raises(ModuleError, match="'left' is not a connection"):
        loader.switch_off(["left"])
    with pytest.raises(ModuleError, match="'join' is not installed"):
        loader.switch_off(["join"])
    write_addon("more", {"depends": ["join"]})
    newer = make_loader()
    newer.install(["more"])
    with pytest.raises(ModuleError, match="still needed by more"):
        newer.switch_off(["join"])
    write_addon("self", {"depends": ["left"], "connects": SENTENCE, "auto_install": True})
    with pytest.raises(ManifestError, match="switched on by hand"):
        make_loader()


def test_the_page_offers_what_is_possible(loader):
    with loader.install(["left"]).environment() as env:
        modules = env["sys.module"]
        assert not modules.search([("is_possible", "=", True)])
        join = modules.search([("name", "=", "join")])
        assert join.connection_text == SENTENCE and join.connected_apps == "Left + Right"
    with loader.install(["right"]).environment() as env:
        join = env["sys.module"].search([("is_possible", "=", True)])
        assert join.name == "join" and not join.is_on
        join.action_switch_on()
        assert not loader.installed().get("join")  # only once the request is over
        env.cr.commit()
    assert not loader.installed()["join"].off
    with loader.registry().environment() as env:
        env["sys.module"].search([("name", "=", "join")]).action_switch_off()
        env.cr.commit()
    assert loader.installed()["join"].off


@pytest.mark.sqlite_only
def test_switching_waits_for_who_writes_meanwhile(loader, monkeypatch):
    """Somebody else's write between what switching reads and what it writes does not end it."""
    loader.install(["join"])
    read = Loader.installed
    others = []

    def installed(self, cr=None):
        rows = read(self, cr)
        if cr is not None and not others:
            others.append(threading.Thread(target=write))
            others[0].start()
            others[0].join(1)  # done by then, or waiting for its turn
        return rows

    def write():
        with loader.database.cursor(immediate=True) as cr:
            cr.execute(sa.text("UPDATE sys_module SET summary = 'Busy' WHERE name = 'left'"))

    monkeypatch.setattr(Loader, "installed", installed)
    for switch in (loader.switch_off, loader.install, loader.upgrade, loader.uninstall):
        others.clear()
        switch(["join"])
        others[0].join()


def test_switched_off_and_on_more_than_once(loader):
    loader.install(["join"])
    for _ in range(2):
        loader.switch_off(["join"])
        with loader.install(["join"]).environment() as env:
            assert shown(env) == (True, True, True)
            assert not env["sys.module"].search([("aside", "!=", False)])
            env["sys.module"].search([("name", "=", "join")]).aside = False  # as 0.4.0 left it
            env.cr.commit()
    loader.upgrade(["join"])
