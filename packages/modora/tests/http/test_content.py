# SPDX-License-Identifier: Apache-2.0
"""P5.8: attachment downloads (streamed from the file store) and uploads."""

import io

import pytest

from modora.addons.base.models.sys_attachment import filestore_of
from modora.tools.filestore import FileStore, checksum


@pytest.fixture
def logged_in(client, login):
    login(client)
    return client


def test_download_from_the_file_store(logged_in, env):
    content = b"%PDF-1.7 report " * 1000
    attachment = env["sys.attachment"].create({"name": "report.pdf", "content": content})
    env.cr.commit()
    assert attachment.store_path  # the test registry has a data dir
    response = logged_in.get(f"/web/content/{attachment.id}")
    assert response.status_code == 200
    assert response.content == content
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].startswith("inline")
    assert response.headers["etag"] == f'"{checksum(content)}"'
    assert response.headers["x-content-type-options"] == "nosniff"
    download = logged_in.get(f"/web/content/{attachment.id}?download=1")
    assert download.headers["content-disposition"].startswith("attachment")
    assert 'filename="report.pdf"' in download.headers["content-disposition"]
    cached = logged_in.get(
        f"/web/content/{attachment.id}", headers={"If-None-Match": response.headers["etag"]}
    )
    assert cached.status_code == 304 and cached.content == b""
    partial = logged_in.get(f"/web/content/{attachment.id}", headers={"Range": "bytes=0-7"})
    assert partial.status_code == 206 and partial.content == b"%PDF-1.7"


def test_database_contents_and_url_attachments(logged_in, env):
    attachment = env["sys.attachment"].create({"name": "a.txt", "db_content": b"in the db",
                                               "mimetype": "text/plain"})  # fmt: skip
    link = env["sys.attachment"].create(
        {"name": "site", "type": "url", "url": "https://example.com/x"}
    )
    bad = env["sys.attachment"].create({"name": "js", "type": "url", "url": "javascript:alert(1)"})
    env.cr.commit()
    response = logged_in.get(f"/web/content/{attachment.id}")
    assert response.content == b"in the db"
    assert response.headers["content-type"].startswith("text/plain")
    redirect = logged_in.get(f"/web/content/{link.id}", follow_redirects=False)
    assert redirect.status_code == 303 and redirect.headers["location"] == "https://example.com/x"
    assert logged_in.get(f"/web/content/{bad.id}", follow_redirects=False).status_code == 404


def test_active_content_is_never_shown_inline(logged_in, env):
    page = env["sys.attachment"].create({"name": "x.html", "content": b"<script>alert(1)</script>"})
    svg = env["sys.attachment"].create({"name": "x.svg", "content": b"<svg onload='alert(1)'/>"})
    env.cr.commit()
    for attachment in (page, svg):
        response = logged_in.get(f"/web/content/{attachment.id}")
        assert response.headers["content-disposition"].startswith("attachment")


def test_download_access(client, login, env):
    order = env["web.order"].create({"name": "CONTENT-1", "document": b"%PDF-1.4 secret"})
    admin_file = env["sys.attachment"].create({"name": "admin.txt", "content": b"x"})
    linked = env["sys.attachment"].create({"name": "linked.txt", "content": b"y",
                                           "res_model": "auth.group",
                                           "res_id": env.ref("base.group_admin").id})  # fmt: skip
    env.cr.commit()
    assert client.get(f"/web/content/{admin_file.id}").status_code == 401  # not logged in
    login(client)
    assert client.get(f"/web/content/{admin_file.id}").status_code == 200  # users read files
    assert client.get("/web/content/999999").status_code == 404
    # a record's attachment needs read access to the record (demo users read groups)
    assert client.get(f"/web/content/{linked.id}").status_code == 200
    linked.res_model = "sys.config"  # demo users cannot read system parameters
    env.cr.commit()
    assert client.get(f"/web/content/{linked.id}").status_code == 403
    linked.public = True
    env.cr.commit()
    assert client.get(f"/web/content/{linked.id}").status_code == 200
    field = client.get(f"/web/content/web.order/{order.id}/document")
    assert field.status_code == 200 and field.content == b"%PDF-1.4 secret"
    assert field.headers["content-type"] == "application/pdf"
    assert client.get(f"/web/content/web.order/{order.id}/name").status_code == 404
    assert client.get(f"/web/content/web.order/{order.id}/secret").status_code == 404


def test_binary_column_fields(logged_in, env):
    order = env["web.order"].create({"name": "CONTENT-2", "raw": b"\x89PNG\r\n\x1a\nimage"})
    empty = env["web.order"].create({"name": "CONTENT-3"})
    env.cr.commit()
    response = logged_in.get(f"/web/content/web.order/{order.id}/raw?filename=pic.png&download=1")
    assert response.content == b"\x89PNG\r\n\x1a\nimage"
    assert response.headers["content-type"] == "image/png"
    assert 'filename="pic.png"' in response.headers["content-disposition"]
    assert logged_in.get(f"/web/content/web.order/{empty.id}/raw").status_code == 204
    assert logged_in.get(f"/web/content/web.order/{empty.id}/document").status_code == 204


def test_upload(logged_in, env):
    order = env["web.order"].create({"name": "UPLOAD-1"})
    env.cr.commit()
    big = b"0123456789abcdef" * 200_000  # 3.2 MB: streamed to the file store in chunks
    response = logged_in.post(
        "/web/upload",
        files=[("file", ("big.bin", io.BytesIO(big), "application/x-evil")),
               ("file", ("notes.txt", io.BytesIO(b"hello"), "text/plain"))],
        data={"res_model": "web.order", "res_id": str(order.id)},
    )  # fmt: skip
    assert response.status_code == 200, response.text
    first, second = response.json()
    assert (first["name"], first["size"], first["checksum"]) == ("big.bin", len(big), checksum(big))
    assert first["mimetype"] == "application/octet-stream"  # guessed, not the client's claim
    assert (second["name"], second["mimetype"]) == ("notes.txt", "text/plain")
    env.invalidate_all()
    stored = env["sys.attachment"].browse(first["id"])
    assert stored.res_model == "web.order" and stored.res_id == order.id
    assert stored.create_uid == env.ref("base.user_demo")
    store = filestore_of(env)
    assert isinstance(store, FileStore) and store.read(stored.store_path) == big
    assert logged_in.get(f"/web/content/{stored.id}").content == big


def test_upload_errors(logged_in, env):
    assert logged_in.post("/web/upload", data={"x": "1"}).status_code == 400
    upload = [("file", ("a.txt", io.BytesIO(b"a"), "text/plain"))]
    unknown = logged_in.post("/web/upload", files=upload, data={"res_model": "no.model"})
    assert unknown.status_code == 400
    forbidden = logged_in.post(
        "/web/upload", files=[("file", ("a.txt", io.BytesIO(b"a"), "text/plain"))],
        data={"res_model": "auth.group", "res_id": str(env.ref("base.group_admin").id)},
    )  # fmt: skip
    assert forbidden.status_code == 403  # attaching needs write access to the record
    assert logged_in.post("/web/upload", files=[("file", ("a", io.BytesIO(b"a"), "x/y"))],
                          headers={"X-CSRF-Token": "wrong"}).status_code == 403  # fmt: skip


def test_write_stream(tmp_path):
    store = FileStore(tmp_path / "store")
    relative, size, digest = store.write_stream(io.BytesIO(b"abc" * 1000), chunk_size=7)
    assert (size, digest) == (3000, checksum(b"abc" * 1000))
    assert store.read(relative) == b"abc" * 1000
    assert store.write_stream(io.BytesIO(b"abc" * 1000))[0] == relative  # stored once
    assert list(store.files()) == [relative]  # no temporary files left
