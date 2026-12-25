# SPDX-License-Identifier: Apache-2.0
"""P4.5: portable archives; a SQLite dump loads into the test backend (PostgreSQL with --db=pg)."""

import zipfile
from datetime import date

import pytest

from modora.modules import Loader
from modora.modules.archive import ArchiveError, dump, load, read_manifest
from modora.tools import json as fast_json


@pytest.mark.parametrize("kind", ["folder", "bucket"])
def test_sqlite_dump_loads_into_the_test_backend(tmp_path, database, kind, request):
    source = Loader(f"sqlite:///{(tmp_path / 'src.db').as_posix()}", data_dir=tmp_path / "a")
    registry = source.init(with_demo=True)
    with registry.environment() as env:
        company = env.ref("base.main_company")
        company.write({"logo": b"\x89PNG logo", "phone": "+1 555"})
        env["sys.sequence"].create({"name": "S", "code": "s", "number_next": 41})
        env["auth.group"].create({"name": "Δ Unicode ✓", "comment": "multi\nline"})
        env.ref("base.lang_fr_FR").active = True
    archive = tmp_path / "dump.zip"
    manifest = dump(source, archive)
    source.database.dispose()
    assert manifest["dialect"] == "sqlite"
    versions = {name: source.addons[name].manifest.version for name in ("base", "web")}
    assert manifest["modules"] == versions
    assert read_manifest(archive)["tables"] == manifest["tables"]
    with zipfile.ZipFile(archive) as files:
        stored = [name for name in files.namelist() if name.startswith("filestore/")]
        assert len(stored) == 1
        header = fast_json.loads(files.open("tables/auth_user.jsonl").readline())
        assert "login" in header

    storage = request.getfixturevalue("bucket_storage") if kind == "bucket" else None
    target = Loader(database, data_dir=tmp_path / "b", storage=storage)
    restored = load(target, archive)
    assert (tmp_path / "b" / "filestore").exists() == (kind == "folder")
    assert restored.modules == ("base", "web")
    with restored.environment() as env:
        company = env.ref("base.main_company")
        assert company.logo == b"\x89PNG logo"
        assert env["auth.group"].search([("name", "like", "Unicode")]).comment == "multi\nline"
        assert env["sys.sequence"].next_by_code("s") == "41"
        assert env.ref("base.lang_fr_FR").active
        assert env.ref("base.user_admin").has_group("base.group_user")
        assert env["sys.config"].get_param("database.create_date")
        user = env["auth.user"].create({"name": "After", "login": "after"})
        assert user.id == 5  # sequences continue after the loaded ids (root, admin, public, demo)
        assert user.create_date.date() >= date(2026, 1, 1)
    with pytest.raises(ArchiveError, match="not empty"):
        load(target, archive)


def test_invalid_archives(tmp_path):
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as files:
        files.writestr("modora-dump.json", fast_json.dumps({"format": 99}))
    with pytest.raises(ArchiveError, match="unsupported archive format"):
        read_manifest(bad)
    with pytest.raises(ArchiveError, match="not a Modora archive"):
        read_manifest(tmp_path / "missing.zip")
