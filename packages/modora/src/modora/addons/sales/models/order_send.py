# SPDX-License-Identifier: Apache-2.0
"""*Send*: a quotation or an order goes to its customer, with a link of their own each."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from html import escape
from typing import Any

from modora import _, _for, ui, view
from modora.exceptions import UserError
from modora.orm import Command, api, fields, models
from modora.tools.formatting import format_field

DAYS = 30


class SalesSend(models.TransientModel):
    _name = "sales.send"
    _description = "Send a quotation"

    order_id = fields.Many2one("sales.order", string="Order", required=True, ondelete="cascade")
    contact_ids = fields.Many2many("contact.contact", string="To")
    subject = fields.Char(required=True)
    body = fields.Html(string="Message")
    with_link = fields.Boolean(string="Private link", default=True,
                               help="They read it online, ask, sign or decline there, without "
                                    "an account.")  # fmt: skip
    link_until = fields.Date(string="The link works until")
    with_document = fields.Boolean(string="Attach the PDF", default=True)

    def default_get(self, fields_list: Any) -> dict[str, Any]:
        """The customer, with the text of the email template of quotations or orders."""
        values = super().default_get(fields_list)
        order = self.env["sales.order"].browse(self.env.context.get("active_id") or [])
        if not order:
            return values
        order.check_access("read")
        lang = order.contact_id.sudo().lang_id.code or self.env.lang
        text = order.with_context(lang=lang)._email_text()
        today = fields.Date.today(self)
        found = {
            "order_id": order.id, "subject": text["subject"], "body": text["body_html"],
            "contact_ids": [Command.set(order.contact_id.ids if order.contact_id.email else [])],
            "link_until": max(order.valid_until or today + timedelta(days=DAYS), today),
        }  # fmt: skip
        return {**values, **{name: found[name] for name in found if name in fields_list}}

    def _compute_display_name(self) -> None:
        for wizard in self:
            wizard.display_name = _("Send {order}", order=wizard.order_id.name or "")

    def action_send(self) -> dict[str, Any]:
        """Email it to each of them, and mark a draft as sent."""
        self.ensure_one()
        order = self.order_id
        order.check_access("write")
        if not self.contact_ids:
            raise UserError(_("Choose who gets it."))
        without = self.contact_ids.filtered(lambda contact: not contact.email)
        if without:
            raise UserError(_("{name} has no email address.", name=without[0].name))
        if self.with_link and (not self.link_until or self.link_until < fields.Date.today(self)):
            raise UserError(_("Say until when the link works."))
        if order.state == "draft":
            order.action_mark_sent()
            if order.state == "draft":  # a rule was made since this was opened
                return {"type": "close"}
        order._subscribe({order.id: self.contact_ids.ids})
        documents: dict[str | None, list[tuple[bytes, str]]] = {}
        for contact in self.contact_ids:
            lang = contact.sudo().lang_id.code or self.env.lang
            if self.with_document and lang not in documents:
                documents[lang] = [order.with_context(lang=lang)._document()]
            body, link = self.body or "", None
            if self.with_link:
                until = datetime.combine(self.link_until, time(23, 59, 59))
                link, address = order._link_issue(contact, until, lang)
                body += link._button(address, _for(lang, "Read it online"))
            message = order._message_post(
                body_html=body, subject=self.subject, message_type="email",
                recipient_ids=contact.ids, notify_followers=False,
                attachments=[(name, content) for content, name in documents.get(lang, [])],
            )  # fmt: skip
            if link:
                link._sent_with(message)
        return {"type": "close"}

    @view(id="send_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("action_send", string="Send", class_="md-primary")),
            ui.sheet(
                ui.group(
                    ui.field("order_id", invisible=True),
                    ui.field("contact_ids", widget="many2many_tags"),
                    ui.field("subject"), ui.field("body"),
                    ui.field("with_link"), ui.field("link_until", invisible="not with_link"),
                    ui.field("with_document"),
                    name="send",
                ),
            ),
            string="Send", create=False, delete=False,
        )  # fmt: skip


class SalesOrderSend(models.Model):
    _inherit = "sales.order"

    @api.private
    def _email_text(self) -> dict[str, str]:
        """Subject and body of the email of this order: the company's template, else a short
        text in the language of the context."""
        company = self.company_id.sudo()
        if company.sales_mail_template_id:
            found = company.sales_mail_template_id._render(self)
            return {"subject": found["subject"], "body_html": found["body_html"]}
        total = self._money(self.total)
        if self.state == "confirmed":
            text = _("Thank you for your order {name} of {total}.", name=self.name, total=total)
        else:
            text = _("Here is our quotation {name} for {total}.", name=self.name, total=total)
            if self.valid_until:
                day = format_field(self, "valid_until")
                text += " " + _("It is valid until {day}.", day=day)
        dear = _("Dear {name},", name=self.contact_id.name)
        regards, me = _("Kind regards,"), self.env.user.name
        return {
            "subject": f"{self.company_id.name}: {self._title()}",
            "body_html": f"<p>{escape(dear)}</p><p>{escape(text)}</p>"
                         f"<p>{escape(regards)}<br>{escape(me)}</p>",
        }  # fmt: skip

    def action_send(self) -> dict[str, Any] | bool:
        """Write to the customer, with the quotation."""
        self.ensure_one()
        self.check_access("write")
        if self.state not in ("draft", "sent", "confirmed"):
            raise UserError(_("Use “Change” to make a new version first."))
        self._check_lines()
        if not self._cleared("action_send"):
            return True
        action = self.env["sys.action"].load_action("sales.action_send")
        return {**action, "context": {"active_id": self.id}}

    def action_open_online(self) -> dict[str, Any]:
        """The customer's page, with a new link: its address can be sent by any other way."""
        self.ensure_one()
        if self.state == "draft":
            raise UserError(_("Mark it as sent first: a customer sees no drafts."))
        until = max(self.valid_until or fields.Date.today(self), fields.Date.today(self))
        _link, address = self._link_issue(
            self.contact_id, datetime.combine(until, time(23, 59, 59)),
            self.contact_id.sudo().lang_id.code,
        )  # fmt: skip
        return {"type": "url", "url": address, "target": "new"}
