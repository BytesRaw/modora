# SPDX-License-Identifier: Apache-2.0
"""What came, by hand: what was expected, what is here, and what is still missing."""

from __future__ import annotations

from html import escape
from typing import Any

import sqlalchemy as sa

from modora import _, ui, view
from modora.exceptions import UserError
from modora.orm import Command, api, fields, models


class PurchasingReceipt(models.Model):
    _name = "purchasing.receipt"
    _description = "Receipt"
    _order = "date desc, id desc"

    order_id = fields.Many2one("purchasing.order", string="Order", required=True, readonly=True,
                               index=True, ondelete="cascade")  # fmt: skip
    contact_id = fields.Many2one(related="order_id.contact_id", string="Supplier")
    date = fields.Date(string="Received on", required=True, readonly=True)
    user_id = fields.Many2one("auth.user", string="Received by", readonly=True,
                              ondelete="set null")  # fmt: skip
    reference = fields.Char(string="Delivery note", readonly=True)
    line_ids = fields.One2many("purchasing.receipt.line", "receipt_id", string="What came",
                               readonly=True)  # fmt: skip

    def _compute_display_name(self) -> None:
        for receipt in self:
            receipt.display_name = receipt.reference or receipt.order_id.name

    @view(id="receipt_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("date"), ui.field("order_id"), ui.field("contact_id"),
            ui.field("reference"), ui.field("user_id", widget="many2one_avatar"),
            create=False, delete=False,
        )  # fmt: skip

    @view(id="receipt_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("order_id"), ui.field("contact_id"), name="order"),
                    ui.group(ui.field("date"), ui.field("reference"),
                             ui.field("user_id", widget="many2one_avatar"), name="receipt"),
                ),
                ui.field("line_ids", ui.list(ui.field("name"), ui.field("quantity"),
                                             ui.field("unit_id")), nolabel=True, readonly=True),
            ),
            create=False, delete=False, edit=False,
        )  # fmt: skip

    @view(id="receipt_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(ui.field("order_id"), ui.field("reference"), ui.field("date"),
                         ui.group_by("date"), ui.group_by("user_id"))  # fmt: skip


class PurchasingReceiptLine(models.Model):
    _name = "purchasing.receipt.line"
    _description = "Line of a receipt"

    receipt_id = fields.Many2one("purchasing.receipt", string="Receipt", required=True, index=True,
                                 ondelete="cascade")  # fmt: skip
    line_id = fields.Many2one("purchasing.order.line", string="Line of the order", index=True,
                              ondelete="set null")  # fmt: skip
    name = fields.Char(string="What")
    quantity = fields.Float(digits=(16, 6))
    unit_id = fields.Many2one("catalog.unit", string="Unit", ondelete="restrict")


class PurchasingOrderReceive(models.Model):
    _inherit = "purchasing.order"

    receipt_ids = fields.One2many("purchasing.receipt", "order_id", string="Receipts",
                                  readonly=True, copy=False)  # fmt: skip

    def action_receive(self) -> dict[str, Any]:
        """Say what came."""
        self.ensure_one()
        self.check_access("write")
        self._check_receivable()
        action = self.env["sys.action"].load_action("purchasing.action_receive")
        return {**action, "context": {"active_id": self.id}}

    @api.tool(confirm=True)
    @api.batch_action("Receive all", icon="box", sequence=4,
                      confirm="Is everything of these orders here?")  # fmt: skip
    def action_receive_all(self) -> bool:
        """Everything that was still to come of these orders is here."""
        self.check_access("write")
        self._check_receivable()
        lines = self.mapped("line_ids").filtered("quantity_missing")
        self._receive({line.id: line.quantity_missing for line in lines})
        return True

    @api.private
    def _check_receivable(self) -> None:
        for order in self:
            if order.state != "ordered":
                raise UserError(_("{order} is not ordered yet.", order=order.name))

    @api.private
    def _receive(self, quantities: dict[int, float], day: Any = None, reference: str = "") -> Any:
        """Add ``{line id: quantity}`` to what came of these orders, and leave a receipt for
        each. Two people who receive at the same moment both count."""
        lines = self.env["purchasing.order.line"].browse(sorted(quantities)).exists()
        if not lines or not lines.mapped("order_id") <= self:
            raise UserError(_("Say what came."))
        table = lines._sa_table
        self.env.flush_all()
        self.env.cr.execute(
            sa.select(table.c.id).where(table.c.id.in_(lines.ids)).order_by(table.c.id)
            .with_for_update()
        )  # fmt: skip
        lines.invalidate_recordset()
        day = day or fields.Date.today(self)
        lines._write_each([
            {"quantity_received": (line.quantity_received or 0.0) + quantities[line.id],
             "date_received": max(day, line.date_received or day)}
            for line in lines
        ])  # fmt: skip
        receipts = self.env["purchasing.receipt"].sudo().create([
            {"order_id": order.id, "date": day, "user_id": self.env.uid,
             "reference": reference or False,
             "line_ids": [Command.create({"line_id": line.id, "name": line._short(),
                                          "quantity": quantities[line.id],
                                          "unit_id": line.unit_id.id})
                          for line in lines if line.order_id == order]}
            for order in lines.mapped("order_id")
        ])  # fmt: skip
        self._message_log_many({
            receipt.order_id.id: f"<p>{escape(_('Received:'))}</p><ul>" + "".join(
                f"<li>{escape(f'{line.quantity:g} {line.unit_id.name or str()}'.strip())} "
                f"{escape(line.name or '')}</li>" for line in receipt.line_ids) + "</ul>"
            for receipt in receipts
        })  # fmt: skip
        return receipts

    @api.private
    def _missing_lines(self) -> Any:
        """What is still to come of these orders, the latest first."""
        return self.mapped("line_ids").filtered("quantity_missing")


class PurchasingReceive(models.TransientModel):
    _name = "purchasing.receive"
    _description = "Receive what came"

    order_id = fields.Many2one("purchasing.order", string="Order", required=True,
                               ondelete="cascade")  # fmt: skip
    date = fields.Date(string="Received on", required=True, default=fields.Date.today)
    reference = fields.Char(string="Delivery note")
    line_ids = fields.One2many("purchasing.receive.line", "receive_id", string="What came")

    def default_get(self, fields_list: Any) -> dict[str, Any]:
        """All that is still to come."""
        values = super().default_get(fields_list)
        order = self.env["purchasing.order"].browse(self.env.context.get("active_id") or [])
        if not order:
            return values
        order.check_access("read")
        found = {
            "order_id": order.id,
            "line_ids": [Command.create({"line_id": line.id, "quantity": line.quantity_missing})
                         for line in order._missing_lines()],
        }  # fmt: skip
        return {**values, **{name: found[name] for name in found if name in fields_list}}

    def _compute_display_name(self) -> None:
        for wizard in self:
            wizard.display_name = _("Receive {order}", order=wizard.order_id.name or "")

    def action_receive(self) -> dict[str, Any]:
        """Take in what came."""
        self.ensure_one()
        order = self.order_id
        order.check_access("write")
        order._check_receivable()
        quantities: dict[int, float] = {}
        for line in self.line_ids:
            if (line.quantity or 0.0) < 0:
                raise UserError(_("Less than nothing does not come. Correct what is received on "
                                  "the order itself."))  # fmt: skip
            if line.quantity:
                quantities[line.line_id.id] = quantities.get(line.line_id.id, 0.0) + line.quantity
        order._receive(quantities, self.date, (self.reference or "").strip())
        return {"type": "close"}

    @view(id="receive_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("action_receive", string="Receive", class_="md-primary")),
            ui.sheet(
                ui.group(
                    ui.group(ui.field("order_id", readonly=True), name="order"),
                    ui.group(ui.field("date"), ui.field("reference"), name="note"),
                ),
                ui.field("line_ids", ui.list(
                    ui.field("line_id", column_invisible=True), ui.field("label", readonly=True),
                    ui.field("missing", readonly=True), ui.field("quantity"),
                    ui.field("unit_id", readonly=True),
                    editable="bottom", create=False,
                ), nolabel=True),
            ),
            string="Receive", create=False, delete=False,
        )  # fmt: skip


class PurchasingReceiveLine(models.TransientModel):
    _name = "purchasing.receive.line"
    _description = "Line of what came"

    receive_id = fields.Many2one("purchasing.receive", required=True, ondelete="cascade")
    line_id = fields.Many2one("purchasing.order.line", string="Line", required=True,
                              ondelete="cascade")  # fmt: skip
    label = fields.Text(related="line_id.label", string="What")
    missing = fields.Float(related="line_id.quantity_missing", string="Still to come")
    quantity = fields.Float(string="Came", digits=(16, 6))
    unit_id = fields.Many2one(related="line_id.unit_id", string="Unit")
