# SPDX-License-Identifier: Apache-2.0
"""Attachments: files linked to records, kept in the file store or in the database.

``content`` reads and writes the bytes. Contents go to the database's file store, a folder or a
bucket (:mod:`modora.tools.filestore`); without one they are kept in the ``db_content`` column.

``fields.Binary(attachment=True)`` fields keep their values in attachments with ``res_model``,
``res_id`` and ``res_field`` set; such attachments are deleted with their record.
"""

from __future__ import annotations

import base64
import mimetypes
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa

from modora import _, ui, view
from modora.exceptions import AccessError, ValidationError
from modora.orm import api, fields, models
from modora.orm.domains import And, Cond, Node, Or, RecordsOf
from modora.tools.filestore import FileStore, checksum
from modora.tools.images import image_info

if TYPE_CHECKING:
    from modora.tools.bucket import BucketStore

ATTACHMENT_TYPES = [("binary", "File"), ("url", "URL")]


def filestore_of(env: Any) -> FileStore | BucketStore | None:
    """The file store of the environment's database (``None``: files stay in the database)."""
    return env.registry.storage.store(env.registry.database)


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
    if image := image_info(content):  # WebP
        return image.mimetype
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

    # ------------------------------------------------------------ access
    @api.private
    def _access_info(self, operation: str) -> tuple[bool, Node | None]:
        """The rules of ``sys.access``, and the record the attachment belongs to: an
        attachment of a record is reached only by users who may read that record (public
        attachments and attachments of no record excepted), for every operation."""
        allowed, rule = super()._access_info(operation)
        env = self.env
        if env.su or not allowed or "sys.access" not in self.pool:
            return allowed, rule
        key = ("attachment.parents", env.uid, env.audience)
        cache = env.transaction.access_cache
        parents = cache.get(key)
        if parents is None:
            parents = cache[key] = self._parent_rule()
        return True, parents if rule is None else And((rule, parents))

    @api.private
    def _parent_rule(self) -> Node:
        """``res_model`` empty, the attachment public, or its record readable by the user."""
        whole: list[str] = []
        ruled: list[Node] = []
        for name, cls in self.env.registry.models.items():
            if cls._abstract or name == self._name:
                continue
            readable, rule = self.env[name]._access_info("read")
            if not readable:
                continue
            if rule is None:
                whole.append(name)
            else:
                ruled.append(And((Cond("res_model", "=", name),
                                  Cond("res_id", "in", RecordsOf(name, rule)))))  # fmt: skip
        options: list[Node] = [Cond("res_model", "=", False), Cond("public", "=", True)]
        if whole:
            options.append(Cond("res_model", "in", tuple(sorted(whole))))
        return Or((*options, *ruled))

    @api.constrains("type", "url")
    def _check_url(self) -> None:
        for attachment in self:
            if attachment.type == "url" and not attachment.url:
                raise ValidationError(
                    _(
                        "Attachment {attachment}: a URL attachment needs a URL.",
                        attachment=attachment.name,
                    )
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
        with self.env.cr.outside():  # reading the list of a large bucket takes a while
            return store.collect_garbage(referenced, grace_seconds)

    @api.private
    def _attach_to(self, record: Any) -> None:
        """Files a user sends with something on ``record``: those they uploaded for it, linked to
        nothing yet, become the record's, so whoever reads it reads them. Files of other records
        are shared as they are; one that somebody else has uploaded and not sent is refused."""
        record.ensure_one()
        self.check_access("read")
        loose = self.sudo().filtered(lambda file: not file.res_model and not file.public)
        if not self.env.su and any(file.create_uid.id != self.env.uid for file in loose):
            raise AccessError(_("Only files you uploaded can be sent."))
        if loose:
            loose.write({"res_model": record._name, "res_id": record.id})

    # ------------------------------------------------------------ views
    @api.readonly
    def action_open_record(self) -> dict[str, Any]:
        """Open the record the file belongs to."""
        self.ensure_one()
        if not self.res_model or not self.res_id:
            raise ValidationError(_("This file belongs to no record."))
        return self.env["sys.action"]._open_record(self.res_model, self.res_id)

    @view(id="attachment_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("name"), ui.field("res_model"), ui.field("res_id", optional="hide"),
            ui.field("res_field"), ui.field("mimetype"), ui.field("size", sum="Total"),
            ui.field("create_uid"), ui.field("create_date", string="Added"),
        )  # fmt: skip

    @view(id="attachment_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("action_open_record", string="Open the record",
                                invisible="not res_model or not res_id")),
            ui.sheet(
                ui.group(
                    ui.group(ui.field("name"), ui.field("type"),
                             ui.field("content", invisible="type != 'binary'"),
                             ui.field("url", invisible="type != 'url'"),
                             ui.field("description"), name="main"),
                    ui.group(ui.field("res_model"), ui.field("res_id"),
                             ui.field("res_field", invisible="not res_field"),
                             ui.field("public"), ui.field("mimetype", readonly=True),
                             ui.field("size"), ui.field("checksum", invisible="not checksum"),
                             name="record"),
                ),
            )
        )  # fmt: skip

    @view(id="attachment_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name"), ui.field("res_model"), ui.field("mimetype"),
            ui.filter("documents", "Attached by people", domain=[("res_field", "=", False)]),
            ui.filter("fields", "Values of fields", domain=[("res_field", "!=", False)]),
            ui.filter("public", "Public", domain=[("public", "=", True)]),
            ui.group_by("res_model"), ui.group_by("mimetype"), ui.group_by("create_uid"),
        )  # fmt: skip
