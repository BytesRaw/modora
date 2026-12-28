# SPDX-License-Identifier: Apache-2.0
"""P25.5: `modora backup`: made, listed, restored and compared, in a folder and in a bucket."""

from __future__ import annotations

import re
import zipfile

import pytest

from modora.db.manage import SCRATCH, database_exists, list_databases
from modora.modules import Loader
from modora.tests.s3 import S3Server
from modora.tools import json as fast_json


@pytest.fixture(params=["folder", "bucket"])
def place(request, monkeypatch, tmp_path):
    """Where backups go; gives a function with the names of the files there."""
    if request.param == "folder":
        yield lambda: sorted(p.name for p in (tmp_path / "data" / "backups").rglob("*.*"))
        return
    with S3Server() as s3:
        for name, value in s3.options.items():
            monkeypatch.setenv(f"MODORA_S3_{name.upper()}", value)
        monkeypatch.setenv("MODORA_BACKUP_TO", "s3://safe/modora")
        yield lambda: sorted(key.rpartition("/")[2] for key in s3.objects)


def _attach(url, tmp_path, content):
    registry = Loader(url, data_dir=tmp_path / "data").registry()
    with registry.environment() as env:
        env["sys.attachment"].create({"name": "file.txt", "content": content})
    registry.database.dispose()


def _change(path, member, change):
    """Rewrite one member of an archive."""
    with zipfile.ZipFile(path) as archive:
        held = {name: archive.read(name) for name in archive.namelist()}
    held[member] = change(held[member])
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in held.items():
            archive.writestr(name, content)


def test_a_backup_is_restored_and_compared(cli, db_urls, tmp_path, place):
    url, other = db_urls("acme"), db_urls("again")
    cli("db", "init", "-d", url, "--admin-password", "x", "--with-demo")
    _attach(url, tmp_path, b"kept")
    assert "no backups in" in cli("backup", "list", "-d", url).output
    failed = cli("backup", "verify", "-d", url, ok=False)
    assert failed.exit_code == 1 and "there is no backup" in failed.output

    made = cli("backup", "now", "-d", url).output
    (name,) = place()
    assert made.startswith(name) and name.endswith("-manual.zip")
    assert name in cli("backup", "list", "-d", url).output
    checked = cli("backup", "verify", "-d", url).output
    counts = re.search(r"(\d+) tables, (\d+) rows and 1 files restored and equal", checked)
    assert counts and int(counts[1]) > 40 and int(counts[2]) > 200, checked
    registry = Loader(url).registry()
    with registry.environment() as env:
        row = env["sys.backup"].search([])
        assert (row.state, row.name) == ("done", name) and not row.problems
        assert row.date_checked and row.size_mb > 0
    registry.database.dispose()

    assert "restored into" in cli("backup", "restore", other, "-d", url).output
    copy = Loader(other, data_dir=tmp_path / "data").registry()
    with copy.environment() as env:
        assert env["sys.attachment"].search([("name", "=", "file.txt")]).content == b"kept"
    copy.database.dispose()
    again = cli("backup", "restore", other, "-d", url, ok=False)
    assert again.exit_code == 1 and "not empty" in again.output


def test_what_does_not_match_is_found(cli, db_urls, tmp_path):
    url = db_urls("acme")
    cli("db", "init", "-d", url, "--admin-password", "x")
    _attach(url, tmp_path, b"kept")
    cli("backup", "now", "-d", url)
    (path,) = (tmp_path / "data" / "backups").rglob("*.zip")
    with zipfile.ZipFile(path) as archive:
        (stored,) = [n for n in archive.namelist() if n.startswith("filestore/")]
    good = path.read_bytes()
    _change(path, stored, lambda _content: b"other")
    failed = cli("backup", "verify", "-d", url, ok=False)
    assert failed.exit_code == 1 and "does not match its checksum" in failed.output
    path.write_bytes(good[: len(good) // 2])  # a disk that was full
    failed = cli("backup", "verify", "-d", url, ok=False)
    assert failed.exit_code == 1 and "not a Modora archive" in failed.output
    registry = Loader(url).registry()
    with registry.environment() as env:
        assert "not a Modora archive" in env["sys.backup"].search([]).problems
    registry.database.dispose()
    path.write_bytes(good)
    for wrong in ("../acme.zip", ".hidden", "none.zip"):
        assert cli("backup", "verify", wrong, "-d", url, ok=False).exit_code == 1
    cli("backup", "verify", path.name, "-d", url)


def test_rows_that_differ_are_named():
    from modora.backup import _different

    def lines(*rows):
        return [fast_json.dumps(row) + b"\n" for row in rows]

    class Saved(list):
        def readline(self):
            return self.pop(0)

    head = ["id", "name"]
    one, two = [1, "a"], [2, "b"]

    def compare(saved, restored):
        return _different(Saved(lines(*saved)), iter(lines(*restored)))

    assert compare([head, one, two], [head, one, two]) == (2, "")
    assert compare([head, one, two], [head, one, [2, "c"]]) == (2, "row 2 is not what was saved")
    assert compare([head, one, two], [head, one])[1] == "row 2 and those after it are missing"
    assert compare([head, one], [head, one, two])[1] == "there are more rows than were saved"
    # a module was upgraded since: what both have is compared
    assert compare([[*head, "old"], [1, "a", 9]], [["name", "id", "new"], ["a", 1, 0]]) == (1, "")


def test_the_scratch_database_is_gone_and_never_served(cli, db_urls, tmp_path, monkeypatch):
    from modora import backup

    url = db_urls("acme")
    cli("db", "init", "-d", url, "--admin-password", "x")
    cli("backup", "now", "-d", url)
    seen = []

    def compare(copy, *_args):
        seen.append(copy.database.url)
        assert database_exists(copy.database.url) and copy.database.name.startswith(SCRATCH)
        assert copy.database.name not in list_databases(copy.database.url)
        raise RuntimeError("stopped")

    monkeypatch.setattr(backup, "_compare", compare)
    loader = Loader(url, data_dir=tmp_path / "data")
    with pytest.raises(RuntimeError, match="stopped"):
        backup.verify(loader)
    loader.database.dispose()
    assert not database_exists(seen[0])


def test_the_schedule(cli, db_urls):
    url = db_urls("acme")
    cli("db", "init", "-d", url, "--admin-password", "x")
    assert "no scheduled backups" in cli("backup", "schedule", "-d", url).output
    shown = cli("backup", "schedule", "daily", "--at", "3", "--tz", "Asia/Riyadh", "--keep", "14",
                "-d", url).output  # fmt: skip
    assert "daily at 03:00 (Asia/Riyadh), the last 14 are kept; next: " in shown
    assert cli("backup", "schedule", "hourly", "-d", url, ok=False).exit_code == 1
    assert cli("backup", "schedule", "--tz", "Mars/Base", "-d", url, ok=False).exit_code == 1
    assert "daily at 03:00" in cli("backup", "schedule", "-d", url).output
    assert "no scheduled" in cli("backup", "schedule", "never", "-d", url).output


def test_searches_find_what_was_restored(cli, db_urls, caplog):
    url, other = db_urls("acme"), db_urls("again")
    cli("db", "init", "-d", url, "--admin-password", "x", "-i", "contact")
    registry = Loader(url).registry()
    with registry.environment() as env:
        env["contact.contact"].create([{"name": "Zebulon Quark"}, {"name": "Somebody"}])
    registry.database.dispose()
    cli("backup", "now", "-d", url)
    assert "not dumped" not in caplog.text
    cli("backup", "restore", other, "-d", url)
    copy = Loader(other).registry()
    with copy.environment() as env:
        assert [name for _id, name in env["contact.contact"].name_search("quark")] == [
            "Zebulon Quark"
        ]
        if env.cr.dialect == "sqlite":
            import sqlalchemy as sa

            table = sa.table("contact_contact__search")
            assert env.cr.execute(sa.select(sa.func.count()).select_from(table)).scalar_one() >= 2
    copy.database.dispose()
