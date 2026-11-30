# SPDX-License-Identifier: Apache-2.0
"""Attachments: files linked to records, kept in the file store or in the database.

``content`` reads and writes the bytes. When the registry has a ``data_dir``, contents go to
the database's file store (``<data_dir>/filestore/<database>/``, see
:mod:`modora.tools.filestore`); without one they are kept in the ``db_content`` column.

``fields.Binary(attachment=True)`` fields keep their values in attachments with ``res_model``,
``res_id`` and ``res_field`` set; such attachments are deleted with their record.
"""

from __future__ import annotations

import base64
import mimetypes
from typing import Any

import sqlalchemy as sa

from modora.exceptions import ValidationError
from modora.orm import api, fields, models
from modora.tools.filestore import FileStore, checksum, store_dir

ATTACHMENT_TYPES = [("binary", "File"), ("url", "URL")]


def filestore_of(env: Any) -> FileStore | None:
    """The file store of the environment's database (``None`` without a data dir)."""
    registry = env.registry
    if registry.data_dir is None:
        return None
    return FileStore(store_dir(registry.data_dir, registry.database))


def _guess_mimetype(name: str | None, content: bytes) -> str:
    guessed = mimetypes.guess_type(name or "")[0]
    if guessed:
        return guessed
    signatures = {
        b"%PDF-": "application/pdf",
        b"\x89PNG\r\n\x1a\n": "image/png",
        b"\xff\xd8\xff": "image/jpeg",
        b"GIF8": "image/gif",
        b"PK\x03\x04": "application/zip",
    }
    for magic, mimetype in signatures.items():
        if content.startswith(magic):
            return mimetype
    return "application/octet-stream"


class SysAttachment(models.Model):
    _name = "sys.attachment"
    _description = "Attachment"
    _order = "id desc"

    name = fields.Char(required=True)
    description = fields.Text()
    res_model = fields.Char(string="Model", help="Model of the record the file belongs to.")
    res_id = fields.Integer(string="Record id")
    res_field = fields.Char(string="Field", help="Binary field the attachment stores, if any.")
    type = fields.Selection(ATTACHMENT_TYPES, default="binary", required=True)
    url = fields.Char()
    content = fields.Binary(
        compute="_compute_content", inverse="_inverse_content", help="The file's bytes."
    )
    db_content = fields.Binary(string="Content in the database")
    store_path = fields.Char(help="Path in the file store (empty when kept in the database).")
    size = fields.Integer(readonly=True)
    checksum = fields.Char(readonly=True, index=True, help="SHA-256 of the content.")
    mimetype = fields.Char()
    public = fields.Boolean(help="Readable without access to the linked record.")
    company_id = fields.Many2one("org.company", ondelete="set null")

    _res_index = models.Index("res_model", "res_id")

    @api.constrains("type", "url")
    def _check_url(self) -> None:
        for attachment in self:
            if attachment.type == "url" and not attachment.url:
                raise ValidationError(
                    f"Attachment {attachment.name}: a URL attachment needs a URL."
                )

    @api.depends("store_path", "db_content")
    def _compute_content(self) -> None:
        store = filestore_of(self.env)
        for attachment in self:
            if attachment.store_path and store is not None:
                attachment.content = store.read(attachment.store_path)
            else:
                attachment.content = attachment.db_content

    def _inverse_content(self) -> None:
        store = filestore_of(self.env)
        for attachment in self:
            content = attachment.content
            if isinstance(content, str):
                content = base64.b64decode(content)
            values: dict[str, Any]
            if not content:
                values = {"store_path": None, "db_content": None, "size": 0, "checksum": None}
            elif store is not None:
                values = {"store_path": store.write(content), "db_content": None}
            else:
                values = {"store_path": None, "db_content": content}
            if content:
                values.update(size=len(content), checksum=checksum(content))
                if not attachment.mimetype:
                    values["mimetype"] = _guess_mimetype(attachment.name, content)
            attachment.write(values)

    @api.private
    def _gc_file_store(self, grace_seconds: float = 3600) -> list[str]:
        """Delete files of the file store that no attachment refers to (older than the grace
        period); returns their paths. Meant to run as a scheduled job."""
        store = filestore_of(self.env)
        if store is None:
            return []
        self.env.flush_all()
        table = self._sa_table
        stmt = sa.select(table.c.store_path).where(table.c.store_path.is_not(None)).distinct()
        referenced = set(self.env.cr.execute(stmt).scalars().all())
        return store.collect_garbage(referenced, grace_seconds)
