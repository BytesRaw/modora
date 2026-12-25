# SPDX-License-Identifier: Apache-2.0
"""P4.4: sys.attachment, the file store and Binary(attachment=True) fields."""

import base64

import pytest

from modora import fields, models
from modora.addons.base.models import MODELS as BASE_MODELS
from modora.addons.base.models.sys_attachment import filestore_of
from modora.exceptions import ValidationError
from modora.orm import Environment

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 16


@pytest.fixture(params=["folder", "bucket"], autouse=True)
def storage(request, env, monkeypatch):
    """Both kinds of file store."""
    if request.param == "bucket":
        storage = request.getfixturevalue("bucket_storage")
        monkeypatch.setattr(env.registry, "storage", storage)
    return request.param


def test_content_goes_to_the_file_store(env):
    store = filestore_of(env)
    assert store is not None
    attachment = env["sys.attachment"].create({"name": "notes.txt", "content": b"hello"})
    env.flush_all()
    assert attachment.store_path and not attachment.db_content
    assert store.read(attachment.store_path) == b"hello"
    assert (attachment.size, attachment.mimetype) == (5, "text/plain")
    assert attachment.checksum == attachment.store_path.rsplit("/", 1)[1]
    env.invalidate_all()
    assert attachment.content == b"hello"
    attachment.content = base64.b64encode(b"bye").decode()  # base64 text is accepted
    assert attachment.size == 3
    assert attachment.read(["content"])[0]["content"] == b"bye"
    attachment.content = None
    assert (attachment.store_path, attachment.size, attachment.checksum) == (None, 0, None)


def test_mimetype_sniffing_and_url_attachments(env):
    image = env["sys.attachment"].create({"name": "logo", "content": PNG})
    assert image.mimetype == "image/png"
    given = env["sys.attachment"].create(
        {"name": "x", "content": b"{}", "mimetype": "application/json"}
    )
    assert given.mimetype == "application/json"
    link = env["sys.attachment"].create({"name": "site", "type": "url", "url": "https://x.test"})
    assert link.content is None
    with pytest.raises(ValidationError, match="needs a URL"):
        env["sys.attachment"].create({"name": "site", "type": "url"})


def test_garbage_collection_keeps_referenced_files(env):
    attachment = env["sys.attachment"].create({"name": "a", "content": b"keep me"})
    removed = env["sys.attachment"]._gc_file_store(grace_seconds=0)
    assert attachment.store_path not in removed
    assert attachment.content == b"keep me"


def test_binary_attachment_field(env):
    company = env.ref("base.main_company")
    attachments = env["sys.attachment"]
    company.logo = PNG
    stored = attachments.search([("res_model", "=", "org.company"), ("res_id", "=", company.id)])
    assert (stored.res_field, stored.mimetype, stored.content) == ("logo", "image/png", PNG)
    env.invalidate_all()
    assert company.logo == PNG
    assert company.read(["logo"])[0]["logo"] == PNG
    assert "logo" not in {c.name for c in company._sa_table.columns}
    copy = company.copy({"name": "Copy Co"})
    assert copy.logo == PNG
    assert attachments.search_count([("res_model", "=", "org.company")]) == 2
    copy.logo = False
    assert attachments.search_count([("res_model", "=", "org.company")]) == 1
    copy.logo = b"other"
    copy.unlink()
    assert attachments.search_count([("res_model", "=", "org.company")]) == 1
    created = env["org.company"].create({"name": "Born with logo", "logo": PNG})
    assert created.logo == PNG
    field = env["sys.model.field"].search([("model", "=", "org.company"), ("name", "=", "logo")])
    assert (field.type, field.store, field.computed) == ("binary", False, False)


class Picture(models.Model):
    _name = "test.picture"
    _description = "Picture"

    name = fields.Char()
    image = fields.Binary(attachment=True)


def test_attachment_fields_without_file_store_use_the_database(database):
    from modora.orm import Registry

    registry = Registry(database, [*BASE_MODELS, Picture])  # no data_dir: no file store
    registry.sync_schema()
    with registry.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        env["auth.user"].create({"name": "Root", "login": "__root__"})  # owns what root creates
        picture = env["test.picture"].create({"name": "p", "image": b"raw"})
        attachment = env["sys.attachment"].search([("res_model", "=", "test.picture")])
        assert attachment.db_content == b"raw" and not attachment.store_path
        env.invalidate_all()
        assert picture.image == b"raw"
        new = env["test.picture"].new({"name": "draft"})
        assert new.image is None


def test_replacing_an_attachment_field_guesses_its_type_again(database):
    from modora.orm import Registry
    from modora.tests import make_png

    registry = Registry(database, [*BASE_MODELS, Picture])
    registry.sync_schema()
    with registry.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        env["auth.user"].create({"name": "Root", "login": "__root__"})
        picture = env["test.picture"].create({"name": "p", "image": b"GIF89a\x01\x00\x01\x00"})
        attachment = env["sys.attachment"].search([("res_model", "=", "test.picture")])
        assert attachment.mimetype == "image/gif"
        picture.image = make_png()
        env.flush_all()
        env.invalidate_all()
        assert attachment.mimetype == "image/png" and picture.image == make_png()


def test_attachment_field_needs_base(database):
    from modora.orm import Registry

    with pytest.raises(TypeError, match=r"sys\.attachment"):
        Registry(database, [Picture])
    with pytest.raises(TypeError, match="excludes compute"):

        class Broken(models.Model):
            _name = "test.broken"
            image = fields.Binary(attachment=True, compute="_x")

        Registry(database, [*BASE_MODELS, Broken])


class Document(models.Model):
    _name = "test.document"
    _description = "Document"

    name = fields.Char()
    raw = fields.Binary()
    scan = fields.Binary(attachment=True)


def test_read_spec_reads_binary_sizes_without_content(database):
    from modora.orm import Registry
    from modora.tests import assert_query_count

    registry = Registry(database, [*BASE_MODELS, Document])
    registry.sync_schema()
    with registry.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        env["auth.user"].create({"name": "Root", "login": "__root__"})
        docs = env["test.document"].create(
            [{"name": "full", "raw": b"12345", "scan": b"abc"}, {"name": "empty"}]
        )
        docs.browse(docs.ids[0]).raw = b"1234567"  # pending write: flushed before the sizes
        env.invalidate_all()
        spec = {"name": {}, "raw": {"size": True}, "scan": {"size": True}}
        with assert_query_count(cr, 3):  # the names, the column's lengths, the attachments' sizes
            rows = docs.read_spec(spec)
        assert rows == [
            {"id": docs.ids[0], "name": "full", "raw": 7, "scan": 3},
            {"id": docs.ids[1], "name": "empty", "raw": None, "scan": None},
        ]
        assert docs.env.transaction.cache.get(docs._fields["raw"], {}).get(docs.ids[0]) is None
        page = docs.search_read_spec(spec, [("name", "=", "full")])
        assert page["records"][0]["raw"] == 7
        # without "size" the content reads as before
        assert docs.browse(docs.ids[0]).read_spec({"raw": {}})[0]["raw"] == b"1234567"
