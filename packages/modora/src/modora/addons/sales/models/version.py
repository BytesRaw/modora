# SPDX-License-Identifier: Apache-2.0
"""What an order said before it was changed."""

from __future__ import annotations

from typing import Any

from modora import _, ui, view
from modora.exceptions import UserError
from modora.orm import Command, api, fields, models

HEAD = ("contact_id", "currency_id", "pricelist_id", "billing_address_id", "delivery_address_id",
        "intro", "terms")  # fmt: skip
LINE = ("sequence", "kind", "product_id", "description", "quantity", "unit_id", "price",
        "price_manual", "price_rule_id", "discount", "tax_rule_id", "optional",
        "chosen")  # fmt: skip


class SalesOrderVersion(models.Model):
    _name = "sales.order.version"
    _description = "Version of an order"
    _order = "version desc, id desc"

    order_id = fields.Many2one("sales.order", string="Order", required=True, ondelete="cascade",
                               index=True)  # fmt: skip
    version = fields.Integer(required=True)
    date = fields.Datetime(string="Until", required=True, default=fields.Datetime.now)
    user_id = fields.Many2one("auth.user", string="Changed by", ondelete="set null",
                              default=lambda self: self.env.uid)  # fmt: skip
    currency_id = fields.Many2one("locale.currency", string="Currency", ondelete="restrict")
    total = fields.Monetary()
    document = fields.Binary(attachment=True, string="As it was printed")
    document_name = fields.Char()
    content = fields.Json(private=True)

    def _compute_display_name(self) -> None:
        for version in self:
            version.display_name = _("Version {number}", number=version.version)

    @api.model
    @api.private
    def _keep(self, order: Any) -> Any:
        """Keep ``order`` as it is now."""
        full = order.sudo()
        document, name = order._document()
        return self.sudo().create({
            "order_id": order.id, "version": order.version, "user_id": self.env.uid,
            "currency_id": order.currency_id.id, "total": order.total, "document": document,
            "document_name": name,
            "content": {
                "head": {key: _plain(full[key]) for key in HEAD},
                "lines": [{**{key: _plain(line[key]) for key in LINE},
                           "tax_ids": line.tax_ids.ids, "option_ids": line.option_ids.ids}
                          for line in full.line_ids],
            },
        })  # fmt: skip

    def action_restore(self) -> bool:
        """Make the order what it was in this version, as a new draft."""
        self.ensure_one()
        order = self.order_id
        order.check_access("write")
        order._check_nothing_done()
        order.action_revise()
        content = self.sudo().content
        order._open().write({
            key: value for key, value in content["head"].items()
            if self._is_there(order._fields[key], value)
        })  # fmt: skip
        lines = self.env["sales.order.line"]
        order._open().write({"line_ids": [Command.clear(), *(
            Command.create({
                **{key: value if self._is_there(lines._fields[key], value) else False
                   for key, value in vals.items() if not key.endswith("_ids")},
                "tax_ids": [Command.set(self.env["catalog.tax"].sudo().browse(vals["tax_ids"]).exists().ids)],
                "option_ids": [Command.set(vals["option_ids"])],
            }) for vals in content["lines"]
        )]})  # fmt: skip
        order._message_post(
            body_html=f"<p>{_('Back to version {number}.', number=self.version)}</p>"
        )
        return True

    @api.private
    def _is_there(self, field: Any, value: Any) -> bool:
        if field.type != "many2one" or not value:
            return True
        return bool(self.env[field.comodel_name].sudo().browse(value).exists())

    def write(self, vals: Any) -> bool:
        raise UserError(_("A version stays as it was."))

    @view(id="order_version_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("version"), ui.field("date"), ui.field("user_id"), ui.field("total"),
            ui.field("document", widget="binary", options={"filename_field": "document_name"}),
            ui.field("document_name", column_invisible=True),
            ui.button("action_restore", string="Put back", confirm="Make a new draft of this version?"),
        )  # fmt: skip


def _plain(value: Any) -> Any:
    return (value.id or False) if hasattr(value, "_fields") else value
