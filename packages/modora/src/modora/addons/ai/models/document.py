# SPDX-License-Identifier: Apache-2.0
"""The text of documents for models that cannot read the files themselves: PDFs (``pypdf``),
spreadsheets and CSV (the import readers), plain text. Extracted once per content (by
checksum) and kept."""

from __future__ import annotations

import base64
import hashlib
import io
import logging
from typing import Any

import sqlalchemy as sa

from modora.ai import Document, Image, Part
from modora.orm import api, fields, models
from modora.tools.tabular import TabularError, read_table

_logger = logging.getLogger(__name__)

#: Longest text kept per document (characters).
MAX_TEXT = 200_000
#: Most pages read from a PDF, rows from a sheet.
MAX_PAGES = 300
MAX_ROWS = 5_000
SHEETS = {
    "text/csv", "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.oasis.opendocument.spreadsheet",
}  # fmt: skip
TEXTS = {"application/json", "application/xml", "application/x-yaml", "text/markdown"}


def extract_text(data: bytes, mimetype: str | None, name: str | None = None) -> str:
    """The text of a file ("" when it has none that can be read)."""
    mimetype = (mimetype or "").split(";")[0].strip().lower()
    try:
        if mimetype == "application/pdf" or data[:5] == b"%PDF-":
            return _pdf_text(data)
        if mimetype in SHEETS or (name or "").lower().endswith((".csv", ".xlsx", ".xls", ".ods")):
            rows = read_table(data, filename=name)[:MAX_ROWS]
            return "\n".join("\t".join("" if c is None else str(c) for c in row) for row in rows)
        if mimetype.startswith("text/") or mimetype in TEXTS:
            return data.decode("utf-8", errors="replace")[:MAX_TEXT]
    except (TabularError, ValueError) as exc:
        _logger.info("cannot read the text of %s: %s", name or mimetype, exc)
    except Exception as exc:  # a damaged file must not stop the assistant
        _logger.warning("cannot read the text of %s: %s", name or mimetype, exc)
    return ""


def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    pages = []
    size = 0
    for number, page in enumerate(reader.pages[:MAX_PAGES], start=1):
        text = (page.extract_text() or "").strip()
        pages.append(f"[Page {number}]\n{text}")
        size += len(text)
        if size > MAX_TEXT:
            break
    return "\n\n".join(pages)[:MAX_TEXT]


class AiDocument(models.Model):
    _name = "ai.document"
    _description = "Text of a document for the assistant"
    _rec_name = "checksum"

    checksum = fields.Char(required=True, index=True, help="SHA-256 of the content.")
    mimetype = fields.Char()
    text = fields.Text()

    _checksum_unique = models.UniqueIndex("checksum")

    @api.model
    @api.private
    def _texts(self, files: list[tuple[str, bytes, str | None, str | None]]) -> dict[str, str]:
        """Texts of ``(checksum, data, mimetype, name)`` by checksum: known ones in one query,
        the others extracted and kept (one insert)."""
        root = self.sudo()
        sums = sorted({checksum for checksum, *_ in files})
        known = {row["checksum"]: row["text"] or ""
                 for row in root.search_read([("checksum", "in", sums)], ["checksum", "text"])}  # fmt: skip
        new = []
        for checksum, data, mimetype, name in files:
            if checksum in known:
                continue
            known[checksum] = extract_text(data, mimetype, name)
            new.append({"checksum": checksum, "mimetype": mimetype, "text": known[checksum]})
        if new:
            root.create(new)
        return known

    @api.model
    @api.private
    def _parts(self, attachments: Any) -> list[Part]:
        """Message parts for attachments (read as superuser: check access first): images as
        images, other files as documents with their text."""
        files = []
        for attachment in attachments.sudo():
            data = attachment.content or b""
            if isinstance(data, str):
                data = base64.b64decode(data)
            checksum = attachment.checksum or hashlib.sha256(data).hexdigest()
            files.append((checksum, data, attachment.mimetype, attachment.name, attachment))
        texts = self._texts([(c, d, m, n) for c, d, m, n, _a in files
                             if not (m or "").startswith("image/")])  # fmt: skip
        parts: list[Part] = []
        for checksum, data, mimetype, name, _attachment in files:
            mimetype = mimetype or "application/octet-stream"
            if mimetype.startswith("image/"):
                parts.append(Image(data, mimetype))
            else:
                parts.append(Document(data, mimetype, name, texts.get(checksum) or None))
        return parts

    @api.model
    @api.private
    def _gc(self) -> int:
        """Forget texts of contents no attachment holds any more; returns how many."""
        self.env.flush_all()
        table = self._sa_table
        attachments = self.env["sys.attachment"]._sa_table
        held = sa.select(attachments.c.id).where(attachments.c.checksum == table.c.checksum)
        result = self.env.cr.execute(sa.delete(table).where(~held.exists()))
        return int(result.rowcount or 0)  # type: ignore[attr-defined]
