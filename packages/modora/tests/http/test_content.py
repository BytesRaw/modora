# SPDX-License-Identifier: Apache-2.0
"""P5.8: attachment downloads (streamed from the file store) and uploads."""

import io
import urllib.request

import pytest

from modora.addons.base.models.sys_attachment import filestore_of
from modora.tools.filestore import FileStore, checksum


@pytest.fixture(params=["folder", "bucket"], autouse=True)
def storage(request, databases, server, monkeypatch):
    """Both kinds of file store."""
    if request.param == "bucket":
        storage = request.getfixturevalue("bucket_storage")
        for registry in (databases["one"], server.registry("one")):
            monkeypatch.setattr(registry, "storage", storage)
    return request.param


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

    rest = logged_in.get(f"/web/content/{attachment.id}", headers={"Range": "bytes=15995-"})
    assert rest.content == content[15995:]
    assert rest.headers["content-range"] == f"bytes 15995-{len(content) - 1}/{len(content)}"
    assert rest.headers["content-length"] == str(len(content) - 15995)
    changed = logged_in.get(
        f"/web/content/{attachment.id}", headers={"Range": "bytes=0-7", "If-Range": '"other"'}
    )
    assert changed.status_code == 200 and changed.content == content
    beyond = logged_in.get(f"/web/content/{attachment.id}", headers={"Range": "bytes=16000-"})
    assert beyond.status_code == 416


def test_a_missing_file(logged_in, env):
    attachment = env["sys.attachment"].create({"name": "gone.txt", "content": b"soon gone"})
    env.cr.commit()
    store = filestore_of(env)
    assert store is not None
    store.remove_all()
    assert logged_in.get(f"/web/content/{attachment.id}").status_code == 404
    env.invalidate_all()
    assert attachment.content is None


def test_signed_addresses_after_the_same_checks(client, login, env, storage, server, monkeypatch):
    if storage == "folder":
        pytest.skip("addresses of a bucket")
    monkeypatch.setattr(server.registry("one").storage, "signed", True)
    attachment = env["sys.attachment"].create({"name": "Résumé.pdf", "content": b"%PDF-1.7 cv"})
    env.cr.commit()
    path = f"/web/content/{attachment.id}"
    assert client.get(path, follow_redirects=False).status_code == 401
    login(client)
    response = client.get(path, follow_redirects=False)
    assert response.status_code == 302 and response.headers["cache-control"] == "no-store"
    with urllib.request.urlopen(response.headers["location"]) as answer:
        assert answer.read() == b"%PDF-1.7 cv"
        assert answer.headers["content-type"] == "application/pdf"
        assert "R%C3%A9sum%C3%A9.pdf" in answer.headers["content-disposition"]


def test_a_bucket_that_does_not_answer(client, login, env, storage, server, monkeypatch):
    if storage == "folder":
        pytest.skip("a folder is always there")
    from modora.tools.filestore import Storage

    attachment = env["sys.attachment"].create({"name": "a.txt", "content": b"a"})
    env.cr.commit()
    login(client)
    monkeypatch.setattr("modora.tools.bucket.time.sleep", lambda seconds: None)
    away = Storage(None, "s3://files", endpoint="http://127.0.0.1:9")
    monkeypatch.setattr(server.registry("one"), "storage", away)
    assert client.get(f"/web/content/{attachment.id}").status_code == 503
    upload = [("file", ("b.txt", io.BytesIO(b"b"), "text/plain"))]
    response = client.post("/web/upload", files=upload)
    assert response.status_code == 503 and "Try again" in response.text
    assert response.headers["retry-after"] == "10"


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


@pytest.mark.parametrize(
    "mimetype",
    ["text/html,", "text/html, text/plain", "text/plain, text/html", "TEXT/HTML ;x", "text/xsl",
     "application/atom+xml", "application/mathml+xml", "image/svg+xml;x", "image/x+xml",
     "multipart/x-mixed-replace", "text/javascript", "text/plain\r\nX-Evil: 1", "nonsense", " "],
)  # fmt: skip
def test_only_known_harmless_types_open_in_the_page(client, login, env, mimetype):
    """The type is what the uploader says: any other than the known ones is a download."""
    login(client, "demo", "demo")
    made = client.post("/rpc/sys.attachment/create", json={"args": [
        {"name": "note", "content": "PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==", "mimetype": mimetype}
    ]})  # fmt: skip
    assert made.status_code == 200, made.text
    found = env["sys.attachment"].search([("name", "=", "note")], order="id desc", limit=1)
    response = client.get(f"/web/content/{found.id}")
    assert response.status_code == 200
    assert response.headers["content-disposition"].startswith("attachment")
    assert "," not in response.headers["content-type"] and "x-evil" not in response.headers
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize("mimetype", ["image/png", "application/pdf", "text/plain; charset=utf-8",
                                      "text/csv", "video/mp4", "audio/ogg", "application/json"])  # fmt: skip
def test_files_people_look_at_open_in_the_page(logged_in, env, mimetype):
    file = env["sys.attachment"].create({"name": "seen", "content": b"x", "mimetype": mimetype})
    env.cr.commit()
    response = logged_in.get(f"/web/content/{file.id}")
    assert response.headers["content-disposition"].startswith("inline")
    assert response.headers["content-type"].startswith(mimetype.split(";")[0])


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
    assert store is not None and store.read(stored.store_path) == big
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
