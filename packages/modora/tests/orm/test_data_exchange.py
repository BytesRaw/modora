# SPDX-License-Identifier: Apache-2.0
"""P7.7: export to rows and files, batch import with a mapping preview (CSV and XLSX)."""

from __future__ import annotations

import base64
from datetime import date, datetime

import pytest
from starlette.testclient import TestClient

from modora.config import Config
from modora.http import Server, StaticDatabases
from modora.modules import Registries
from modora.orm import Environment
from modora.tests import assert_query_count
from modora.tools.tabular import file_type, read_table, write_csv, write_xlsx


@pytest.fixture(scope="module")
def registry(install_modules):
    with install_modules("contact", with_demo=True) as registry:
        with registry.environment() as env:
            env.ref("base.user_admin").write({"password": "admin-pw"})
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.close()


def test_tables_round_trip():
    rows = [["Pen", 2.5, True, date(2026, 1, 2), None], ["Ink, black", 3, False, None, "x"]]
    headers = ["name", "price", "ok", "day", "note"]
    for kind, content in (("csv", write_csv(headers, rows)), ("xlsx", write_xlsx(headers, rows))):
        assert file_type(f"f.{kind}", content) == kind and file_type(None, content) == kind
        table = read_table(content, filename=f"f.{kind}")
        assert table[0] == headers
        assert table[1][0] == "Pen" and table[2][0] == "Ink, black"
        if kind == "xlsx":
            assert table[1][1:4] == [2.5, True, date(2026, 1, 2)]
    semi = "name;city\nAna;Lyon\n".encode("cp1252")
    assert read_table(semi, filename="x.csv") == [["name", "city"], ["Ana", "Lyon"]]


def test_export_rows(env):
    contacts = env["contact.contact"].search([("parent_id", "!=", False)], order="name", limit=2)
    paths = ["name", "parent_id", "parent_id/id", "country_id/code", "tag_ids", "id", ".id",
             "is_company"]  # fmt: skip
    rows = contacts.export_data(paths)
    alice = env.ref("contact.person_alice")
    row = rows[[c.id for c in contacts].index(alice.id)]
    assert row[:4] == ["Alice Martin", "Bluefin Logistics", "contact.company_bluefin", "FR"]
    assert row[5:] == ["contact.person_alice", alice.id, False]
    with pytest.raises(ValueError, match="no field"):
        contacts.export_data(["nope"])
    many = env["contact.contact"].search([])
    with assert_query_count(env, 6, exact=False):
        many.export_data(["name", "parent_id", "country_id/code", "id"])


def test_load_creates_and_updates_all_or_nothing(env):
    contacts = env["contact.contact"]
    fields = ["id", "name", "email", "is_company", "country_id", "tag_ids", "parent_id/id"]
    rows = [
        ["imp.acme", "Acme", "hi@acme.example", "yes", "France", "VIP", ""],
        ["", "Zoe Acme", "", "0", "Saudi Arabia", "", "contact.company_bluefin"],
        ["contact.person_alice", "Alice M.", "alice@new.example", "", "", "VIP, New", ""],
    ]
    vip = env.ref("contact.tag_vip")
    env["contact.tag"].create({"name": "New"})
    result = contacts.load(fields, rows)
    assert result["messages"] == [] and (result["created"], result["updated"]) == (2, 1)
    acme = env.ref("imp.acme")
    assert (acme.name, acme.is_company, acme.country_id.code, acme.tag_ids) == (
        "Acme",
        True,
        "FR",
        vip,
    )
    zoe = contacts.search([("name", "=", "Zoe Acme")])
    assert zoe.parent_id == env.ref("contact.company_bluefin") and zoe.country_id.code == "SA"
    alice = env.ref("contact.person_alice")
    assert alice.name == "Alice M." and len(alice.tag_ids) == 2
    # errors: nothing is written, every error has its row
    bad = contacts.load(
        ["name", "country_id", "is_company", "parent_id/.id"],
        [["Ok", "France", "", ""], ["Bad", "Atlantis", "maybe", "999999"]],
    )
    assert bad["ids"] == [] and bad["created"] == 0
    assert sorted((m["row"], m["field"]) for m in bad["messages"]) == [
        (2, "country_id"), (2, "is_company"), (2, "parent_id"),
    ]  # fmt: skip
    assert not contacts.search([("name", "=", "Ok")])
    with pytest.raises(Exception, match="no field"):
        contacts.load(["nope"], [["x"]])


def test_load_in_batches(env):
    rows = [[f"Batch {i}", f"b{i}@example.com", "France"] for i in range(2000)]
    with assert_query_count(env, 12, exact=False):  # resolve, 2 insert pages, flush …
        result = env["contact.contact"].load(["name", "email", "country_id"], rows)
    assert result["created"] == 2000


def test_import_wizard_preview_dry_run_and_import(env):
    content = write_xlsx(
        ["Name", "Email", "Country", "Is a company", "Unknown"],
        [["Wiz One", "one@x.example", "France", "yes", "?"], ["Wiz Two", "", "Germany", "no", ""]],
    )
    wizard = env["sys.import"].create(
        {"res_model": "contact.contact", "file": base64.b64encode(content).decode(),
         "file_name": "contacts.xlsx"}
    )  # fmt: skip
    preview = wizard.preview()
    assert preview["headers"][:2] == ["Name", "Email"] and preview["count"] == 2
    assert preview["mapping"] == ["name", "email", "country_id", "is_company", None]
    assert preview["rows"][0][0] == "Wiz One"
    assert any(f["name"] == "tag_ids" for f in preview["fields"])
    tested = wizard.execute(preview["mapping"], dry_run=True)
    assert tested["dry_run"] and tested["created"] == 2 and tested["messages"] == []
    assert not env["contact.contact"].search([("name", "like", "Wiz ")])
    done = wizard.execute(preview["mapping"])
    assert done["created"] == 2
    assert env["contact.contact"].search_count([("name", "like", "Wiz ")]) == 2
    csv_wizard = env["sys.import"].create(
        {"res_model": "contact.contact", "file": write_csv(["name"], [["Csv"]]),
         "file_name": "c.csv"}
    )  # fmt: skip
    assert csv_wizard.preview()["mapping"] == ["name"]


def test_files_have_the_times_of_the_user(env):
    """An exported file shows the clock of who exports it, and gives the same moments when it is
    imported again; the API stays in UTC."""
    here = env["sys.cron"].with_context(tz="Asia/Riyadh")
    cron = here.search([], limit=1)
    cron.nextcall = "2025-12-31 22:00:00"
    moment, local = datetime(2025, 12, 31, 22), datetime(2026, 1, 1, 1)
    names = [".id", "nextcall"]
    assert cron.export_data(names) == [[cron.id, moment]]
    rows = cron.export_data(names, local=True)
    assert rows == [[cron.id, local]]
    for kind, content in (("csv", write_csv(names, rows)), ("xlsx", write_xlsx(names, rows))):
        cron.nextcall = "2000-01-01 00:00:00"
        wizard = here.env["sys.import"].create(
            {"res_model": "sys.cron", "file": base64.b64encode(content).decode(),
             "file_name": f"crons.{kind}"}
        )  # fmt: skip
        assert wizard.execute(names)["messages"] == []
        assert cron.nextcall == moment
    # rows of the API are in UTC, unless they say otherwise
    for value, options in (("2025-12-31 22:00:00", {}), ("2026-01-01T01:00:00+03:00", {}),
                           ("2026-01-01 01:00:00", {"tz": "Asia/Riyadh"})):  # fmt: skip
        cron.nextcall = "2000-01-01 00:00:00"
        assert here.load(names, [[cron.id, value]], options)["messages"] == []
        assert cron.nextcall == moment


def test_export_route(registry):
    config = Config.load({}, environ={})
    registries = Registries()
    server = Server(config, databases=StaticDatabases({"x": registry.database}),
                    registries=registries)  # fmt: skip
    try:
        with TestClient(server.app(), headers={"X-Modora-Database": "x"}) as client:
            info = client.post(
                "/web/session/login", json={"login": "admin", "password": "admin-pw"}
            ).json()
            client.headers["X-CSRF-Token"] = info["csrf_token"]
            body = {"model": "contact.contact", "fields": ["name", "country_id/code"],
                    "headers": ["Name", "Country"], "domain": [["is_company", "=", True]]}  # fmt: skip
            response = client.post("/web/export/xlsx", json=body)
            assert response.status_code == 200, response.text
            table = read_table(response.content, filename="x.xlsx")
            assert table[0] == ["Name", "Country"] and len(table) == 4
            csv = client.post("/web/export/csv", json=body)
            assert csv.headers["content-type"].startswith("text/csv")
            assert "attachment" in csv.headers["content-disposition"]
            assert client.post("/web/export/pdf", json=body).status_code == 400
    finally:
        registries.close()
