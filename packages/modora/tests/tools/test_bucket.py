# SPDX-License-Identifier: Apache-2.0
"""P20.4: a file store in a bucket of an S3-compatible service."""

from __future__ import annotations

import io
import os
import time
import urllib.request
from contextlib import closing
from datetime import UTC, datetime

import pytest

from modora.tests.s3 import S3Server
from modora.tools.bucket import EMPTY, Signer
from modora.tools.filestore import (
    FileStore,
    Storage,
    StoreError,
    check_files,
    checksum,
    copy_files,
)


class _Database:
    name, schema = "acme", None


@pytest.fixture
def s3():
    with S3Server() as server:
        yield server


@pytest.fixture
def store(s3):
    storage = Storage(None, "s3://files/prod", **s3.options)
    yield storage.store(_Database())
    storage.close()


def test_signatures_of_the_published_examples():
    """The examples of the documentation of Signature Version 4."""
    signer = Signer("AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY")
    now = datetime(2013, 5, 24, tzinfo=UTC)
    host = "examplebucket.s3.amazonaws.com"
    signed = signer.headers("GET", host, "/test.txt", {}, {"range": "bytes=0-9"}, EMPTY, now)
    assert signed["Authorization"].endswith(
        "SignedHeaders=host;range;x-amz-content-sha256;x-amz-date, Signature="
        "f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"
    )
    query = {"max-keys": "2", "prefix": "J"}
    signed = signer.headers("GET", host, "/", query, {}, EMPTY, now)
    assert signed["Authorization"].endswith(
        "34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7"
    )
    address = signer.address("GET", host, "/test.txt", {}, 86400, now)
    assert address.endswith("aeeed9bbccd4d02ee5c0109b86d86835f995330da4c265957d157751f604d404")


def test_write_read_and_list(s3, store):
    contents = [f"file {n}".encode() for n in range(8)]
    names = [store.write(content) for content in contents]
    assert names[0] == f"{checksum(contents[0])[:2]}/{checksum(contents[0])}"
    assert set(s3.objects) == {f"files/prod/acme/{name}" for name in names}
    assert store.read(names[3]) == contents[3]
    assert store.read("ab/" + "ab" * 32) is None and not store.exists("ab/" + "ab" * 32)
    assert sorted(store.files()) == sorted(names)  # three pages
    with pytest.raises(ValueError, match="invalid file store path"):
        store.read("../../etc/passwd")
    count = len(s3.requests)
    assert store.write(contents[0]) == names[0]  # there already: not sent again
    assert [method for method, _path in s3.requests[count:]] == ["HEAD"]
    s3.objects[f"files/prod/acme/{names[0]}"] = (contents[0], time.time() - 5000)
    store.write(contents[0])
    assert time.time() - s3.objects[f"files/prod/acme/{names[0]}"][1] < 100  # its age starts anew
    assert store.remove_all() == 8 and not s3.objects


def test_streams(store):
    content = os.urandom(3 << 20)
    stream = io.BytesIO(b"head" + content)
    stream.seek(4)
    relative, size, digest = store.write_stream(stream)
    assert (size, digest) == (len(content), checksum(content))
    with store.reading(relative) as chunks:
        assert b"".join(chunks) == content

    class Pipe(io.RawIOBase):
        def __init__(self):
            self.left = io.BytesIO(b"from a pipe")

        def read(self, size=-1):
            return self.left.read(size)

    assert store.write_stream(Pipe())[2] == checksum(b"from a pipe")
    with closing(store.open(relative, "bytes=10-19")) as part:
        assert part.status_code == 206 and part.read() == content[10:20]
    with closing(store.open(relative, f"bytes={len(content)}-")) as part:
        assert part.status_code == 416


def test_garbage(s3, store):
    kept, old, fresh = store.write(b"kept"), store.write(b"old"), store.write(b"fresh")
    for name in (kept, old):
        key = f"files/prod/acme/{name}"
        s3.objects[key] = (s3.objects[key][0], time.time() - 7200)
    assert store.collect_garbage([kept]) == [old]
    assert set(store.files()) == {kept, fresh}


def test_what_goes_wrong_is_tried_again_or_said(s3, store, monkeypatch):
    monkeypatch.setattr("modora.tools.bucket.time.sleep", lambda seconds: None)
    s3.fail(2)
    assert store.write_stream(io.BytesIO(b"in the end"))[1] == 10
    s3.fail(100)
    with pytest.raises(StoreError, match="the bucket files: HTTP 503 SlowDown"):
        store.read(store.key("ab/" + "ab" * 32)[-67:])
    s3.fail(0)
    options = {**s3.options, "secret_key": "wrong"}
    other = Storage(None, "s3://files", **options).store(_Database())
    assert other is not None
    count = len(s3.requests)
    with pytest.raises(StoreError, match="SignatureDoesNotMatch"):
        list(other.files())
    assert len(s3.requests) == count + 1  # asking again would not help
    nobody = Storage(None, "s3://files", endpoint="http://127.0.0.1:9").store(_Database())
    assert nobody is not None
    with pytest.raises(StoreError, match="the bucket files"):
        nobody.write(b"x")


def test_signed_addresses(store, monkeypatch):
    relative = store.write(b"%PDF-1.7 hello")
    answer = {"response-content-type": "application/pdf",
              "response-content-disposition": "inline; filename*=utf-8''R%C3%A9sum%C3%A9.pdf"}  # fmt: skip
    address = store.signed_address(relative, 60, answer)
    with urllib.request.urlopen(address) as response:
        assert response.read() == b"%PDF-1.7 hello"
        assert response.headers["content-type"] == "application/pdf"
        assert "R%C3%A9sum%C3%A9.pdf" in response.headers["content-disposition"]
    with pytest.raises(OSError, match="403"):
        urllib.request.urlopen(address.replace("pdf", "xml"))
    with pytest.raises(OSError, match="403"):
        urllib.request.urlopen(store.signed_address(relative, -1, answer))


def test_storage_addresses(tmp_path):
    assert Storage(None).store(_Database()) is None
    folder = Storage(tmp_path).store(_Database())
    assert isinstance(folder, FileStore) and folder.root == tmp_path / "filestore" / "acme"
    for url in ("https://example.com/x", "s3:///no-bucket", "files"):
        with pytest.raises(ValueError, match="is not s3://"):
            Storage(tmp_path, url)
    assert "secret" not in repr(Signer("a", "secret"))


@pytest.mark.parametrize("way", ["to the bucket", "to the folder"])
def test_a_copy_that_was_stopped_goes_on(store, tmp_path, way):
    folder = FileStore(tmp_path / "store")
    source, target = (folder, store) if way == "to the bucket" else (store, folder)
    names = [source.write(f"content {n}".encode()) for n in range(20)]
    real, count = target.write_stream, 0

    def stops(stream, chunk_size=0):
        nonlocal count
        count += 1
        if count > 7:
            raise KeyboardInterrupt
        return real(stream)

    target.write_stream = stops
    with pytest.raises(KeyboardInterrupt):
        copy_files(source, target, threads=2)
    target.write_stream = real
    there = len(list(target.files()))
    assert 0 < there < 20
    seen = []
    assert copy_files(source, target, progress=lambda done, of: seen.append((done, of))) == (
        20 - there, there, [],
    )  # fmt: skip
    assert seen[-1] == (20 - there, 20 - there)
    assert sorted(target.files()) == sorted(names)
    assert check_files(target, names) == {}


def test_damaged_and_missing_files_are_named(s3, store, tmp_path):
    good, bad = store.write(b"good"), store.write(b"bad")
    s3.objects[f"files/prod/acme/{bad}"] = (b"worse", time.time())
    missing = "ab/" + "ab" * 32
    assert check_files(store, [good, bad, missing]) == {bad: "damaged", missing: "missing"}
    target = FileStore(tmp_path)
    assert copy_files(store, target) == (1, 0, [bad])
    assert list(target.files()) == [good]


def test_large_files_go_in_parts(s3, tmp_path):
    bucket = Storage(None, "s3://files", **s3.options).bucket
    source, back = tmp_path / "a", tmp_path / "b"
    source.write_bytes(content := os.urandom(250_000))
    bucket.upload("big/a.zip", source, part_size=100_000)
    s3.fail(1)
    bucket.upload("big/b.zip", source)
    assert s3.objects["files/big/a.zip"][0] == s3.objects["files/big/b.zip"][0] == content
    assert [(name, size) for name, size, _when in bucket.listed("big/")] == [
        ("a.zip", 250_000), ("b.zip", 250_000),
    ]  # fmt: skip
    assert bucket.download("big/a.zip", back) and back.read_bytes() == content
    assert not bucket.download("big/none.zip", back)
    bucket.close()


def test_parts_that_fail_are_removed(s3, tmp_path, monkeypatch):
    bucket = Storage(None, "s3://files", **s3.options).bucket
    (tmp_path / "a").write_bytes(b"x" * 1000)
    request = bucket.request

    def refuse(method, key="", *, query=None, **options):
        if query and query.get("partNumber") == "2":
            raise StoreError("refused")
        return request(method, key, query=query, **options)

    monkeypatch.setattr(bucket, "request", refuse)
    with pytest.raises(StoreError, match="refused"):
        bucket.upload("a.zip", tmp_path / "a", part_size=400)
    assert not s3.objects and not s3._server.parts
    bucket.close()
