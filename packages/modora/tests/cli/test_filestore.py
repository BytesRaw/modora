# SPDX-License-Identifier: Apache-2.0
"""P20.4: `modora filestore`, and the database commands with files in a bucket."""

from __future__ import annotations

import pytest

from modora.modules import Loader
from modora.tests.s3 import S3Server


@pytest.fixture
def s3(monkeypatch):
    with S3Server() as server:
        for name, value in server.options.items():
            monkeypatch.setenv(f"MODORA_S3_{name.upper()}", value)
        yield server


def _create(url, tmp_path, *contents):
    registry = Loader(url, data_dir=tmp_path / "data").registry()
    with registry.environment() as env:
        for content in contents:
            env["sys.attachment"].create({"name": "file.txt", "content": content})
    registry.database.dispose()


def test_a_store_moves_to_a_bucket_and_back(cli, db_urls, tmp_path, s3, monkeypatch):
    url = db_urls("files")
    cli("db", "init", "-d", url, "--admin-password", "x")
    _create(url, tmp_path, b"one", b"two", b"three")
    result = cli("filestore", "copy", "-d", url, "--to", "s3://acme/prod")
    assert "copied 3 files to s3://acme/prod/" in result.output
    _create(url, tmp_path, b"four")  # somebody worked meanwhile
    assert "copied 1 files" in (again := cli("filestore", "copy", "-d", url, "--to",
                                             "s3://acme/prod")).output  # fmt: skip
    assert "3 were there already" in again.output
    monkeypatch.setenv("MODORA_FILE_STORE", "s3://acme/prod")
    assert "4 of 4 files" in cli("filestore", "check", "-d", url).output
    assert "bucket acme exists" in cli("filestore", "create").output
    key = next(key for key, (content, _when) in s3.objects.items() if content == b"two")
    s3.objects[key] = (b"2", 0.0)
    failed = cli("filestore", "check", "-d", url, ok=False)
    assert failed.exit_code == 1 and f"damaged: {key[-67:]}" in failed.output
    failed = cli("filestore", "copy", "-d", url, "--to", "s3://acme/other", ok=False)
    assert failed.exit_code == 1 and "damaged, not copied" in failed.output
    del s3.objects[key]
    assert "missing" in cli("filestore", "check", "-d", url, ok=False).output
    assert "4 of 4" in cli("filestore", "check", "-d", url, "--in", "folder").output
    result = cli("filestore", "copy", "-d", url, "--from", "folder", "--to", "s3://acme/prod")
    assert "copied 1 files" in result.output
    for wrong in ("s3://acme/prod", ""):
        assert cli("filestore", "copy", "-d", url, "--to", wrong, ok=False).exit_code == 1


def test_databases_with_files_in_a_bucket(cli, db_urls, tmp_path, s3, monkeypatch):
    monkeypatch.setenv("MODORA_FILE_STORE", "s3://acme")
    url, copy = db_urls("a"), db_urls("b")
    cli("db", "init", "-d", url, "--admin-password", "x")
    registry = Loader.from_config(_config(url)).registry()
    with registry.environment() as env:
        env["sys.attachment"].create({"name": "file.txt", "content": b"in the bucket"})
    registry.database.dispose()
    assert not (tmp_path / "data" / "filestore").exists()
    cli("db", "duplicate", copy, "-d", url)
    assert sorted(key.split("/")[1].rsplit("_", 1)[-1] for key in s3.objects) == ["a", "b"]
    assert "1 of 1" in cli("filestore", "check", "-d", copy).output
    cli("db", "drop", "-d", url, "--yes")
    assert len(s3.objects) == 1


def _config(url):
    from modora.config import Config

    return Config.load({"db_url": url})


def test_wrong_options_are_said(cli, db_urls, monkeypatch):
    monkeypatch.setenv("MODORA_FILE_STORE", "https://example.com/files")
    result = cli("db", "init", "-d", db_urls("c"), "--admin-password", "x", ok=False)
    assert result.exit_code == 1 and "is not s3://" in result.output
