# SPDX-License-Identifier: Apache-2.0
"""P4.5: `modora db init|drop|dump|load|duplicate`."""

from pathlib import Path

import pytest

from modora.db import Database
from modora.db.manage import database_exists, resolve_url
from modora.modules import Loader
from modora.tools.filestore import store_dir


def test_resolve_url():
    assert resolve_url("sqlite:///data/main.db", None) == "sqlite:///data/main.db"
    assert resolve_url("sqlite:///data/main.db", "acme") == "sqlite:///data/acme.db"
    assert resolve_url("sqlite:///main.db", "acme.db") == "sqlite:///acme.db"
    assert resolve_url("postgresql://u:p@h:5433/main", "acme") == "postgresql://u:p@h:5433/acme"
    assert resolve_url("sqlite:///x.db", "postgresql://h/acme") == "postgresql://h/acme"
    with pytest.raises(ValueError, match="invalid database name"):
        resolve_url("sqlite:///x.db", "../etc")


def _count(url: str, model: str, domain=None) -> int:
    registry = Loader(url).registry()
    try:
        with registry.environment() as env:
            return env[model].with_context(active_test=False).search_count(domain or [])
    finally:
        registry.database.dispose()


def test_init_and_drop(cli, db_urls):
    url = db_urls("acme")
    result = cli("db", "init", "-d", url, "--with-demo")
    assert "initialized: base" in result.output
    assert _count(url, "auth.user") == 4  # root, admin, public, demo
    again = cli("db", "init", "-d", url, ok=False)
    assert again.exit_code == 1
    assert "already initialized" in again.output
    kept = cli("db", "init", "-d", url, "--if-needed", "--admin-password", "another")
    assert "initialized already" in kept.output
    assert _count(url, "auth.user") == 4
    refused = cli("db", "drop", "-d", url, input="n\n", ok=False)
    assert refused.exit_code == 1
    assert database_exists(url)
    cli("db", "drop", "-d", url, "--yes")
    assert not database_exists(url)
    missing = cli("db", "drop", "-d", url, "--yes", ok=False)
    assert "does not exist" in missing.output


@pytest.mark.sqlite_only
def test_names_resolve_against_the_configured_database(cli, tmp_path):
    cli("db", "init", "acme")  # default config: sqlite:///modora.db → ./acme.db
    assert (tmp_path / "acme.db").is_file()
    assert "base" in cli("module", "list", "-d", "acme", "--installed").output
    cli("db", "drop", "acme", "--yes")
    assert not (tmp_path / "acme.db").exists()


def test_dump_load_and_duplicate(cli, db_urls, addons_dir, tmp_path):
    source, restored, copy = db_urls("source"), db_urls("restored"), db_urls("copy")
    addons = ("--addons-path", str(addons_dir))
    cli("db", "init", "-d", source, "--with-demo", "-i", "shop", *addons)
    archive = tmp_path / "backup.zip"
    result = cli("db", "dump", str(archive), "-d", source, *addons)
    assert "dumped to" in result.output
    cli("db", "load", str(archive), "-d", restored, *addons)
    cli("db", "duplicate", copy, "-d", source, *addons)
    data_dir = tmp_path / "data"
    uuids = {}
    for url in (restored, copy):
        registry = Loader(url, addons_path=[addons_dir], data_dir=data_dir).registry()
        try:
            assert registry.modules == ("base", "shop", "web")
            with registry.environment() as env:
                orders = env["shop.order"].search([], order="name")
                assert orders.mapped("name") == ["SO1", "SO2", "SO3"]
                assert orders[0].document == b"PDF 1"  # attachment content from the file store
                assert env.ref("base.user_demo").has_group("base.group_user")
                # new records get fresh ids after the restored ones
                assert env["shop.order"].create({"name": "SO4"}).id == 4
                uuids[url] = env["sys.config"].get_param("database.uuid")
        finally:
            registry.database.dispose()
    assert store_dir(data_dir, Database(copy)).is_dir()
    assert uuids[copy] != uuids[restored]  # a duplicate is a new database; a restore is not
    not_empty = cli("db", "load", str(archive), "-d", restored, *addons, ok=False)
    assert "not empty" in not_empty.output
    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"nope")
    assert (
        "not a Modora archive" in cli("db", "load", str(bad), "-d", db_urls("x"), ok=False).output
    )


def test_load_needs_the_modules(cli, db_urls, tmp_path: Path):
    from modora.modules.discovery import forget_addons

    folder = tmp_path / "only_here"
    (folder / "cli_only").mkdir(parents=True)
    (folder / "cli_only" / "__manifest__.py").write_text(
        '{"name": "Only here", "version": "0.1.0", "depends": ["base"]}', encoding="utf-8"
    )
    (folder / "cli_only" / "__init__.py").write_text("", encoding="utf-8")
    try:
        source = db_urls("withaddon")
        cli("db", "init", "-d", source, "-i", "cli_only", "--addons-path", str(folder))
        archive = tmp_path / "with-addon.zip"
        cli("db", "dump", str(archive), "-d", source, "--addons-path", str(folder))
        result = cli("db", "load", str(archive), "-d", db_urls("noaddon"), ok=False)
    finally:
        forget_addons(["cli_only"])
    assert result.exit_code == 1
    assert "not available: cli_only" in result.output
