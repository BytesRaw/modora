# SPDX-License-Identifier: Apache-2.0
"""P25.2: `modora host add|remove|list`, and a running server that follows them."""

import time

import pytest
from sqlalchemy.engine import make_url
from starlette.testclient import TestClient

from modora.config import Config
from modora.db.hosts import HostTable, normalize_host
from modora.db.manage import database_name
from modora.http import create_app, server
from modora.modules import Loader


@pytest.fixture
def two(cli, db_urls, monkeypatch):
    """The configured database and another one: their URLs."""
    home, other = db_urls("home"), db_urls("other")
    monkeypatch.setenv("MODORA_DB_URL", home)
    for url in (home, other):
        cli("db", "init", "-d", url, "--admin-password", "admin")
    return home, other


def _address(url: str) -> str | None:
    registry = Loader(url).registry()
    try:
        with registry.environment() as env:
            return env["sys.config"].get_param("web.base_url") or None
    finally:
        registry.database.dispose()


def test_normalize_host():
    assert normalize_host(" Shop.Example.COM. ") == "shop.example.com"
    assert normalize_host("bücher.example") == "xn--bcher-kva.example"
    for wrong in ("", "https://a.example", "a.example:8069", "a.example/x", "*.example", "-a.b",
                  "a..b", "a" * 64 + ".example"):  # fmt: skip
        with pytest.raises(ValueError, match="invalid host name"):
            normalize_host(wrong)


def test_host_commands(cli, two):
    home, url = two
    other = database_name(url)
    assert "dbfilter alone" in cli("host", "list").output
    added = cli("host", "add", "Acme.example", other).output
    assert f"acme.example shows {other}" in added
    assert "links in emails start with https://acme.example" in added
    assert _address(url) == "https://acme.example"
    cli("host", "add", "www.acme.example", other)
    assert _address(url) == "https://acme.example"  # the first one stays the main one
    shown = cli("host", "list").output.splitlines()
    assert [line.split() for line in shown] == [
        ["*", "acme.example", other], ["www.acme.example", other]
    ]  # fmt: skip
    cli("host", "add", "www.acme.example", other, "--main")
    assert _address(url) == "https://www.acme.example"

    taken = cli("host", "add", "acme.example", database_name(home), ok=False)
    assert taken.exit_code == 1
    assert f"belongs to database {other}" in taken.output
    assert "does not exist" in cli("host", "add", "b.example", "nowhere", ok=False).output
    assert "not listed" in cli("host", "remove", "b.example", ok=False).output

    cli("host", "remove", "www.acme.example")  # the next one takes its place
    assert _address(url) == "https://acme.example"
    gone = cli("host", "remove", "acme.example").output
    assert "dbfilter alone" in gone
    assert _address(url) is None


def test_an_address_somebody_chose_stays(cli, two):
    _, url = two
    registry = Loader(url).registry()
    with registry.environment() as env:
        env["sys.config"].set_param("web.base_url", "https://chosen.example/")
    registry.database.dispose()
    cli("host", "add", "acme.example", database_name(url))
    assert _address(url) == "https://chosen.example/"
    cli("host", "remove", "acme.example")
    assert _address(url) == "https://chosen.example/"


def test_errors_show_no_password(cli, db_urls, monkeypatch, two):
    from modora.db.manage import create_database

    empty = db_urls("empty")
    create_database(empty)
    failed = cli("host", "add", "acme.example", empty, ok=False)
    assert failed.exit_code == 1
    assert f"{database_name(empty)} is not initialized" in failed.output
    if password := make_url(empty).password:
        assert f":{password}@" not in failed.output
    assert "dbfilter alone" in cli("host", "list").output  # nothing half done


def test_dropping_a_database_frees_its_hosts(cli, two):
    home, url = two
    cli("host", "add", "acme.example", database_name(url))
    dropped = cli("db", "drop", "-d", url, "--yes").output
    assert "host names removed: acme.example" in dropped
    assert HostTable(home).all() == []


def _wait(answer, expected) -> None:
    until = time.monotonic() + 10
    while (found := answer()) != expected and time.monotonic() < until:
        time.sleep(0.05)
    assert found == expected


def test_a_running_server_follows(cli, two, tmp_path, monkeypatch):
    home, url = two
    names = [database_name(home), database_name(url)]
    config = Config.load(
        {"db_url": home, "data_dir": str(tmp_path / "data")}, environ={}
    )  # fmt: skip
    monkeypatch.setattr(server, "_LIST_TTL", 0.0)
    app = create_app(config)

    def at(host: str, path: str = "/web/database/list"):
        return client.get(path, headers={"Host": host})

    with TestClient(app) as client:
        assert set(names) <= set(at("a.example").json())
        cli("host", "add", "a.example", names[1])
        _wait(lambda: at("a.example").json(), [names[1]])
        assert at("b.example").status_code == 404
        cli("host", "remove", "a.example")
        cli("host", "add", "b.example", names[0])
        _wait(lambda: at("a.example").status_code, 404)
        assert at("b.example").json() == [names[0]]
        # after a quiet time not even the first request gets an old answer
        monkeypatch.setattr(server, "_LIST_TTL", 1000.0)
        monkeypatch.setattr(server, "_LIST_LIMIT", 0.0)
        cli("host", "add", "a.example", names[1])
        assert at("a.example").json() == [names[1]]
