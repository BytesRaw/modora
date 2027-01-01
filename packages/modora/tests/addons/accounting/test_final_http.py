# SPDX-License-Identifier: Apache-2.0
"""RPC, REST and the import of files do not change a posted entry either, whoever asks."""

from __future__ import annotations

import base64

import pytest
from starlette.testclient import TestClient

from modora.config import Config
from modora.http import Server, StaticDatabases
from modora.modules import Registries
from modora.orm import Command, Environment

from .conftest import make_books
from .test_final import rows_of

PASSWORD = "secret-words-9"


@pytest.fixture(scope="module")
def site(install_modules):
    """A served database of its own, as requests commit: ``(server, registry)``."""
    with install_modules("accounting", with_demo=False) as registry:
        registries = Registries(data_dir=registry.data_dir)
        server = Server(Config.load({}, environ={}), registries=registries,
                        databases=StaticDatabases({"site": registry.database}))  # fmt: skip
        with registry.environment() as env:
            books = make_books(env)
            for name in ("bookkeeper", "manager"):
                env["auth.user"].create({
                    "name": name, "login": name, "email": f"{name}@example.com",
                    "password": PASSWORD,
                    "group_ids": [Command.set([env.ref(f"accounting.group_{name}").id])],
                })  # fmt: skip
            entry = env["accounting.entry"].create({
                "date": "2027-05-03", "journal_id": books.general.id, "memo": "Rent",
                "line_ids": [Command.create({"account_id": books.rent.id, "debit": 100}),
                             Command.create({"account_id": books.bank.id, "credit": 100})],
            })  # fmt: skip
            entry.action_post()
            ids = {"entry": entry.id, "line": entry.line_ids[0].id, "rent": books.rent.id,
                   "bank": books.bank.id, "journal": books.general.id}  # fmt: skip
        try:
            yield server, registry, ids
        finally:
            registries.close()


def _rows(registry):
    cr = registry.cursor()
    try:
        return rows_of(Environment(cr, 1, {}, su=True))
    finally:
        cr.close()


@pytest.fixture(params=["bookkeeper", "manager"])
def client(site, request):
    with TestClient(site[0].app()) as client:
        answer = client.post("/web/session/login",
                             json={"login": request.param, "password": PASSWORD})  # fmt: skip
        assert answer.status_code == 200, answer.text
        client.headers["X-CSRF-Token"] = answer.json()["csrf_token"]
        yield client


def _call(client, model, method, *args, ids=(), **kwargs):
    return client.post(f"/rpc/{model}/{method}",
                       json={"ids": list(ids), "args": list(args), "kwargs": kwargs})  # fmt: skip


def test_rpc(site, client):
    _server, registry, ids = site
    entry, line = ids["entry"], ids["line"]
    before = _rows(registry)
    for answer in (
        _call(client, "accounting.entry", "write", {"memo": "Other"}, ids=[entry]),
        _call(client, "accounting.entry", "write", {"state": "draft"}, ids=[entry]),
        _call(client, "accounting.entry", "save", {"memo": "Other"}, {"memo": {}}, ids=[entry]),
        _call(client, "accounting.entry", "write",
              {"line_ids": [["update", line, {"debit": 5}]]}, ids=[entry]),
        _call(client, "accounting.entry", "unlink", ids=[entry]),
        _call(client, "accounting.entry", "action_post", ids=[entry]),
        _call(client, "accounting.entry.line", "write", {"debit": 5}, ids=[line]),
        _call(client, "accounting.entry.line", "unlink", ids=[line]),
        _call(client, "accounting.entry.line", "create",
              {"entry_id": entry, "account_id": ids["rent"], "debit": 5}),
        _call(client, "accounting.entry", "create",
              {"journal_id": ids["journal"], "state": "posted"}),
        # what is private stays so
        _call(client, "accounting.entry", "_post", ids=[entry]),
        _call(client, "accounting.entry", "_write_each", [{"memo": "Other"}], ids=[entry]),
        _call(client, "accounting.journal", "unlink", ids=[ids["journal"]]),
    ):  # fmt: skip
        assert 400 <= answer.status_code < 500, answer.text
        assert _rows(registry) == before


def test_importing_a_file(site, client):
    _server, registry, ids = site
    before = _rows(registry)
    text = f".id,memo\n{ids['entry']},Other\n"
    made = _call(client, "sys.import", "create", {
        "res_model": "accounting.entry", "file_name": "entries.csv",
        "file": base64.b64encode(text.encode()).decode(),
    })  # fmt: skip
    assert made.status_code == 200, made.text
    [wizard] = made.json() if isinstance(made.json(), list) else [made.json()]
    done = _call(client, "sys.import", "execute", [".id", "memo"], ids=[wizard])
    assert done.status_code >= 400 or done.json()["messages"], done.text
    assert _rows(registry) == before


@pytest.mark.parametrize("login", ["bookkeeper", "manager", "admin"])
def test_rest(site, login):
    server, registry, ids = site
    with registry.environment() as env:
        user = env["auth.user"].search([("login", "=", login)])
        key = env["sys.api_key"]._generate(user.id, "test")
    before = _rows(registry)
    headers = {"Authorization": f"Bearer {key}"}
    entry = f"/api/v1/accounting.entry/{ids['entry']}"
    line = f"/api/v1/accounting.entry.line/{ids['line']}"
    with TestClient(server.app(), headers=headers) as client:
        assert client.get(entry).status_code == 200
        for answer in (
            client.patch(entry, json={"memo": "Other"}), client.patch(entry, json={"state": "draft"}),
            client.delete(entry), client.patch(line, json={"debit": 5}), client.delete(line),
            client.post("/api/v1/accounting.entry.line",
                        json={"entry_id": ids["entry"], "account_id": ids["rent"], "debit": 5}),
            client.post("/api/v1/accounting.entry",
                        json={"journal_id": ids["journal"], "state": "posted"}),
        ):  # fmt: skip
            assert 400 <= answer.status_code < 500, answer.text
            assert _rows(registry) == before
