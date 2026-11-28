# SPDX-License-Identifier: Apache-2.0
"""P4.6: `modora shell` (the ARCHITECTURE §9.5 example, on SQLite and PostgreSQL)."""

from modora.modules import Loader

EXAMPLE = """\
print(env["shop.order"].search_count([("state", "=", "draft")]))
print(env.ref("shop.demo_order_1").action_confirm())
env.cr.commit()
"""


def test_shell_example(cli, db_urls, addons_dir):
    url = db_urls("shell")
    addons = ("--addons-path", str(addons_dir))
    cli("db", "init", "-d", url, "--with-demo", "-i", "shop", *addons)
    result = cli("shell", "-d", url, *addons, input=EXAMPLE)
    assert result.output.split() == ["3", "True"]
    registry = Loader(url, addons_path=[addons_dir]).registry()
    try:
        with registry.environment() as env:  # committed by the script
            assert env.ref("shop.demo_order_1").state == "confirmed"
    finally:
        registry.database.dispose()


def test_shell_rolls_back_without_commit(cli, db_urls):
    url = db_urls("rollback")
    cli("db", "init", "-d", url)
    script = 'env["sys.config"].set_param("shell.test", "x")\nprint(Command.clear())\n'
    assert cli("shell", "-d", url, input=script).output.startswith("('clear'")
    check = 'print(env["sys.config"].get_param("shell.test"))\nprint(env.user.login)\n'
    assert cli("shell", "-d", url, input=check).output.split() == ["None", "__system__"]


def test_shell_needs_an_initialized_database(cli, db_urls):
    result = cli("shell", "-d", db_urls("empty"), input="print(1)\n", ok=False)
    assert result.exit_code == 1
    assert "modora db init" in result.output


def test_shell_errors_propagate(cli, db_urls):
    url = db_urls("errors")
    cli("db", "init", "-d", url)
    result = cli("shell", "-d", url, input="raise RuntimeError('boom')\n", ok=False)
    assert result.exit_code != 0
    assert isinstance(result.exception, RuntimeError)
