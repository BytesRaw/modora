# SPDX-License-Identifier: Apache-2.0
"""Quotations customers signed: who, when, from where, and the document as it was signed.

A signature is written once. From the moment it has its document it refuses every change, and so
do the document and the drawing; the superuser is refused too.
"""

from __future__ import annotations

from hashlib import sha256
from typing import Any

from modora import _, ui, view
from modora.exceptions import UserError
from modora.orm import api, fields, models


class SalesSignature(models.Model):
    _name = "sales.signature"
    _description = "Signature of a quotation"
    _order = "date desc, id desc"

    order_id = fields.Many2one("sales.order", string="Order", required=True, readonly=True,
                               ondelete="restrict", index=True)  # fmt: skip
    version = fields.Integer(required=True, readonly=True)
    name = fields.Char(string="Signed by", required=True, readonly=True)
    contact_id = fields.Many2one("contact.contact", string="Link of", ondelete="set null",
                                 readonly=True, help="Whose private link it was signed "
                                 "with.")  # fmt: skip
    date = fields.Datetime(string="Signed on", required=True, readonly=True)
    ip = fields.Char(string="Address", readonly=True)
    browser = fields.Char(readonly=True)
    drawing = fields.Binary(string="Signature", attachment=True, readonly=True)
    document = fields.Binary(string="Signed document", attachment=True, readonly=True)
    document_name = fields.Char(readonly=True)
    checksum = fields.Char(string="SHA-256", readonly=True, help="Of the signed document.")
    currency_id = fields.Many2one("locale.currency", string="Currency", readonly=True,
                                  ondelete="restrict")  # fmt: skip
    total = fields.Monetary(readonly=True)

    _once = models.UniqueIndex("order_id", "version", message="This version is signed already.")

    def _compute_display_name(self) -> None:
        for signature in self:
            signature.display_name = signature.name

    @api.private
    def _seal(self) -> None:
        """Print the order as it is signed, and close the signature."""
        self.ensure_one()
        order = self.order_id
        content, name = order._print()
        self.write({"document": content, "document_name": name})
        self.env.flush_all()
        self.write({"checksum": sha256(content).hexdigest()})  # from here on nothing changes

    @api.private
    def _is_intact(self) -> bool:
        """Whether the document is still the one that was signed."""
        self.ensure_one()
        return sha256(self.sudo().document or b"").hexdigest() == self.checksum

    def write(self, vals: Any) -> bool:
        if any(signature.checksum for signature in self.sudo()):
            raise UserError(_("A signature stays as it was given."))
        return super().write(vals)

    def unlink(self) -> bool:
        if self:
            raise UserError(_("A signature is not deleted."))
        return super().unlink()

    @view(id="signature_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("version"), ui.field("name"), ui.field("date"), ui.field("total"),
            ui.field("document", widget="binary", options={"filename_field": "document_name"}),
            ui.field("document_name", column_invisible=True), ui.field("ip"),
            ui.field("checksum", optional="hide"), ui.field("browser", optional="hide"),
            create=False, delete=False,
        )  # fmt: skip


class SysAttachmentSigned(models.Model):
    _inherit = "sys.attachment"

    @api.private
    def _check_signed(self) -> None:
        ids = [file.res_id for file in self.sudo() if file.res_model == "sales.signature"]
        signed = self.env["sales.signature"].sudo().browse(ids).exists()
        if any(signature.checksum for signature in signed):
            raise UserError(_("A signature stays as it was given."))

    def write(self, vals: Any) -> bool:
        self._check_signed()
        return super().write(vals)

    def unlink(self) -> bool:
        self._check_signed()
        return super().unlink()
