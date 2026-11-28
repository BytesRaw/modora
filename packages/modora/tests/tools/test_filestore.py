# SPDX-License-Identifier: Apache-2.0
"""P4.4: the content-addressed file store."""

import os
import time

import pytest

from modora.tools.filestore import FileStore, checksum


def test_write_read_dedupe(tmp_path):
    store = FileStore(tmp_path / "store")
    relative = store.write(b"hello")
    digest = checksum(b"hello")
    assert relative == f"{digest[:2]}/{digest}"
    assert store.read(relative) == b"hello"
    assert store.write(b"hello") == relative  # same content, same file
    assert list(store.files()) == [relative]
    assert store.read(f"{'0' * 2}/{'0' * 64}") is None
    with pytest.raises(ValueError, match="invalid file store path"):
        store.path("../../etc/passwd")


def test_garbage_collection_respects_references_and_grace(tmp_path):
    store = FileStore(tmp_path)
    kept, dropped, fresh = store.write(b"kept"), store.write(b"dropped"), store.write(b"fresh")
    old = time.time() - 7200
    for relative in (kept, dropped):
        os.utime(store.path(relative), (old, old))
    assert store.collect_garbage([kept], grace_seconds=3600) == [dropped]
    assert sorted(store.files()) == sorted([kept, fresh])
    # rewriting an old file restarts its grace period
    os.utime(store.path(fresh), (old, old))
    store.write(b"fresh")
    assert store.collect_garbage([], grace_seconds=3600) == [kept]
