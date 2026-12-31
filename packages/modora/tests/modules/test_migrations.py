# SPDX-License-Identifier: Apache-2.0
"""P3.5: migration scripts run in order when a module is upgraded."""

import pytest

from modora.exceptions import ValidationError
from modora.modules.migrations import migration_scripts
from modora.tools import sql

V1 = """
from modora import fields, models


class Task(models.Model):
    _name = "todo.task"

    name = fields.Char()
    title = fields.Char()
"""

V2 = """
from modora import fields, models


class Task(models.Model):
    _name = "todo.task"

    name = fields.Char()
    label = fields.Char()  # renamed from title
    done = fields.Boolean()
"""

LOG = """
from modora.tools import sql


def log(env, entry):
    count = "(SELECT count(*) FROM todo_log)"
    env.cr.execute(sql(f"INSERT INTO todo_log (n, entry) VALUES ({count}, :entry)", entry=entry))
"""


def script(body):
    return (
        "from modora.addons.todo.log import log\nfrom modora.tools import sql\n\n\n"
        f"def migrate(env, version):\n{body}\n"
    )


def test_upgrade_runs_scripts_in_order(make_loader, write_addon):
    write_addon("todo", {"depends": ["base"]}, {"__init__.py": V1})
    loader = make_loader()
    loader.init()
    with loader.install(["todo"]).environment() as env:
        env["todo.task"].create([{"name": "a", "title": "First"}, {"name": "b", "title": "Second"}])

    files = {
        "__init__.py": "from . import log\n" + V2,
        "log.py": LOG,
        # 0.1.1 and 0.2.0 run (installed 0.1.0 < version <= 0.2.0); 0.1.0 and 0.3.0 do not
        "migrations/0.1.0/pre_skip.py": script("    raise AssertionError('too old')"),
        "migrations/0.3.0/pre_skip.py": script("    raise AssertionError('too new')"),
        "migrations/0.1.1/pre_a_log_table.py": (
            "from modora.tools import sql\n\n\ndef migrate(env, version):\n"
            "    env.cr.execute(sql('CREATE TABLE todo_log (n INTEGER, entry TEXT)'))\n"
        ),
        "migrations/0.1.1/pre_b_first.py": script("    log(env, f'pre 0.1.1 from {version}')"),
        "migrations/0.2.0/pre_rename.py": script(
            "    log(env, 'pre 0.2.0')\n"
            "    env.cr.execute(sql('ALTER TABLE todo_task RENAME COLUMN title TO label'))"
        ),
        "migrations/0.2.0/post_fill.py": script(
            "    tasks = env['todo.task'].search([])\n"
            "    tasks.write({'done': True})\n"
            "    log(env, 'post 0.2.0 ' + ','.join(sorted(tasks.mapped('label'))))",
        ),
        "migrations/0.1.1/post_first.py": script("    log(env, 'post 0.1.1')"),
        "migrations/0.2.0/end_done.py": script("    log(env, 'end 0.2.0')"),
    }
    path = write_addon("todo", {"depends": ["base"], "version": "0.2.0"}, files)
    assert [p.name for _v, p in migration_scripts(path, "0.1.0", "0.2.0", "pre")] == [
        "pre_a_log_table.py",
        "pre_b_first.py",
        "pre_rename.py",
    ]

    registry = make_loader().upgrade(["todo"])
    with registry.environment() as env:
        entries = env.cr.execute(sql("SELECT entry FROM todo_log ORDER BY n")).scalars().all()
        assert entries == [
            "pre 0.1.1 from 0.1.0",
            "pre 0.2.0",
            "post 0.1.1",
            "post 0.2.0 First,Second",  # the renamed column kept its data
            "end 0.2.0",
        ]
        assert all(env["todo.task"].search([]).mapped("done"))
        assert env["sys.module"].search([("name", "=", "todo")]).version == "0.2.0"


def test_no_scripts_on_install(make_loader, write_addon):
    write_addon(
        "todo",
        {"depends": ["base"]},
        {"__init__.py": V1, "migrations/0.1.0/pre_x.py": script("    raise AssertionError")},
    )
    loader = make_loader()
    loader.init()
    loader.install(["todo"])  # no migration on a fresh install
    loader.upgrade(["todo"])  # same version: nothing to migrate


def test_empty_json_of_older_versions_becomes_null(make_loader, write_addon):
    """Before base 0.1.1 an empty JSON field held the JSON value `null`, which "is empty" did
    not find: the upgrade empties it in the tables of every module."""
    source = """
from modora import fields, models


class Note(models.Model):
    _name = "todo.note"

    name = fields.Char(translate=True)
    data = fields.Json()
    more = fields.Json()
    needed = fields.Json(required=True)
"""
    write_addon("todo", {"depends": ["base"]}, {"__init__.py": source})
    loader = make_loader()
    loader.init()
    with loader.install(["todo"]).environment() as env:
        env["todo.note"].create(
            [
                {"name": "old", "needed": [1]},
                {"name": "text", "data": "null", "more": {"a": None}, "needed": [None]},
                {"name": "new", "more": False, "needed": {}},
            ]
        )
        env.flush_all()
        as_json = "CAST('null' AS jsonb)" if env.cr.dialect == "postgresql" else "'null'"
        for column in ("data", "more"):
            env.cr.execute(sql(f"UPDATE todo_note SET {column} = {as_json} WHERE {column} IS NULL"))
        env.cr.execute(sql("UPDATE sys_module SET version = '0.1.0' WHERE name = 'base'"))
        assert not env["todo.note"].search([("data", "=", None)])

    with make_loader().upgrade(["base"]).environment() as env:
        notes = env["todo.note"].search([], order="id")
        assert notes.filtered_domain([("data", "=", None)]).mapped("name") == ["old", "new"]
        assert notes.search([("data", "=", None)], order="id").mapped("name") == ["old", "new"]
        assert notes.search([("more", "=", None)]).mapped("name") == ["old"]
        assert notes.mapped("data") == [None, "null", None]
        assert notes.mapped("more") == [None, {"a": None}, False]
        assert notes.mapped("needed") == [[1], [None], {}]


BEFORE = """
from modora import fields, models


class Lending(models.Model):
    _name = "todo.lending"
    _description = "Lending"

    name = fields.Char(index=True)
    days = fields.Integer()
    dropped = fields.Char()
    group_ids = fields.Many2many("auth.group")
    paper = fields.Binary(attachment=True)

    _days = models.Constraint("days >= 0", "Not before it began.")


class Reader(models.Model):
    _name = "todo.reader"
    _description = "Reader"

    lending_id = fields.Many2one("todo.lending")
    lending_ids = fields.Many2many("todo.lending")
"""

AFTER = """
from modora import fields, models


class Loan(models.Model):
    _name = "todo.loan"
    _description = "Loan"

    title = fields.Char(index=True)
    days = fields.Integer()
    group_ids = fields.Many2many("auth.group")
    scan = fields.Binary(attachment=True)

    _days = models.Constraint("days >= 0", "Not before it began.")


class Reader(models.Model):
    _name = "todo.reader"
    _description = "Reader"

    lending_id = fields.Many2one("todo.loan")
    lending_ids = fields.Many2many("todo.loan")
"""

RENAMES = """
from modora.modules import rename_field, rename_model


def migrate(env, version):
    rename_model(env, "todo.lending", "todo.loan")
    rename_field(env, "todo.loan", "name", "title")
    rename_field(env, "todo.loan", "paper", "scan")
"""


def test_renamed_models_and_fields_keep_their_data(make_loader, write_addon, table_names):
    write_addon("todo", {"depends": ["base"]}, {"__init__.py": BEFORE})
    loader = make_loader()
    loader.init()
    with loader.install(["todo"]).environment() as env:
        group = env.ref("base.group_user")
        lending = env["todo.lending"].create(
            {"name": "Atlas", "days": 3, "dropped": "x", "group_ids": group.ids, "paper": b"scan"}
        )
        env["todo.reader"].create({"lending_id": lending.id, "lending_ids": lending.ids})
        env["sys.external_id"].create(
            {"module": "x", "name": "atlas", "model": "todo.lending", "res_id": lending.id}
        )

    files = {"__init__.py": AFTER, "migrations/0.2.0/pre_names.py": RENAMES}
    write_addon("todo", {"depends": ["base"], "version": "0.2.0"}, files)
    loader = make_loader()
    before = table_names()
    plan = loader.plan_upgrade(["todo"])
    assert plan.modules == [("todo", "0.1.0", "0.2.0")]
    assert plan.migrations == ["todo: 0.2.0/pre_names.py"]
    assert "todo_loan" in plan.creates
    assert ("todo_lending", 1) in plan.drops  # it does not know what the script will do
    assert table_names() == before  # it only looked

    registry = loader.upgrade(["todo"])
    names = table_names()
    assert "todo_loan" in names
    assert not {name for name in names if "lending" in name and "todo_lending" in name}
    with registry.environment() as env:
        loan = env.ref("x.atlas")
        assert (loan._name, loan.title, loan.days, loan.scan) == ("todo.loan", "Atlas", 3, b"scan")
        assert loan.group_ids == env.ref("base.group_user")
        reader = env["todo.reader"].search([])
        assert reader.lending_id == reader.lending_ids == loan
        with pytest.raises(ValidationError, match="Not before"):
            loan.days = -1
            env.flush_all()
        env.cr.rollback()
    assert loader.plan_upgrade().creates == loader.plan_upgrade().drops == []
    assert registry.sync_schema() == []  # indexes and checks have the new names


def test_the_preview_counts_what_would_be_lost(make_loader, write_addon, table_names):
    write_addon("todo", {"depends": ["base"]}, {"__init__.py": V1})
    loader = make_loader()
    loader.init()
    with loader.install(["todo"]).environment() as env:
        env["todo.task"].create([{"name": "a", "title": "First"}, {"name": "b"}])
    write_addon("todo", {"depends": ["base"]}, {"__init__.py": V2})
    loader = make_loader()
    plan = loader.plan_upgrade()
    assert plan.creates == ["todo_task.done", "todo_task.label"]
    assert plan.drops == [("todo_task.title", 1)]
    loader.upgrade()
    assert loader.plan_upgrade().drops == []


def test_empty_booleans_of_older_versions_get_their_default(make_loader, write_addon):
    """Before base 0.4.0 an upgrade left a new boolean empty in the records of before: no, also
    where its default is yes."""
    source = """
from modora import fields, models


class Note(models.Model):
    _name = "todo.note"

    name = fields.Char()
    active = fields.Boolean(default=True)
    done = fields.Boolean()
"""
    write_addon("todo", {"depends": ["base"]}, {"__init__.py": source})
    loader = make_loader()
    loader.init()
    with loader.install(["todo"]).environment() as env:
        env["todo.note"].create([{"name": "old"}, {"name": "archived", "active": False}])
        env.flush_all()
        env.cr.execute(
            sql("UPDATE todo_note SET active = NULL, done = NULL WHERE name = 'old'"),
        )
        env.cr.execute(sql("UPDATE sys_module SET version = '0.3.0' WHERE name = 'base'"))
        assert not env["todo.note"].search([])

    with make_loader().upgrade(["base"]).environment() as env:
        notes = env["todo.note"].search([])
        assert notes.mapped("name") == ["old"]
        assert not notes.done
