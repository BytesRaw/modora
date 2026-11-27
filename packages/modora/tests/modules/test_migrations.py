# SPDX-License-Identifier: Apache-2.0
"""P3.5: migration scripts run in order when a module is upgraded."""

from modora.modules.migrations import migration_scripts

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
        from modora.tools import sql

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
