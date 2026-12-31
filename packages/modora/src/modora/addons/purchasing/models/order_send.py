# SPDX-License-Identifier: Apache-2.0
"""*Send*: a request or an order goes to its supplier, to each one on their own."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from html import escape
from typing import Any

from modora import _, _for, ui, view
from modora.exceptions import UserError
from modora.orm import Command, api, fields, models
from modora.tools.formatting import format_field
from modora.tools.html import html_to_text

ABOUT = [("document", "The request or the order"), ("late", "What is late")]
DAYS = 60


class PurchasingSend(models.TransientModel):
    _name = "purchasing.send"
    _description = "Send to suppliers"

    order_ids = fields.Many2many("purchasing.order", string="Orders")
    about = fields.Selection(ABOUT, default="document", required=True)
    many = fields.Boolean()
    contact_ids = fields.Many2many("contact.contact", string="To")
    subject = fields.Char()
    body = fields.Html(string="Message", help="Empty: each supplier gets a short text in their "
                                              "language.")  # fmt: skip
    with_link = fields.Boolean(string="Private link", default=True,
                               help="They answer online, without an account.")  # fmt: skip
    link_until = fields.Date(string="The link works until")
    with_document = fields.Boolean(string="Attach the PDF", default=True)

    def default_get(self, fields_list: Any) -> dict[str, Any]:
        """The suppliers; for one of them, the text as well."""
        values = super().default_get(fields_list)
        ids = [i for i in self.env.context.get("order_ids") or [] if type(i) is int]
        orders = self.env["purchasing.order"].browse(ids)
        if not orders:
            return values
        orders.check_access("read")
        about = "late" if self.env.context.get("about") == "late" else "document"
        found = {
            "order_ids": [Command.set(orders.ids)], "about": about, "many": len(orders) > 1,
            "contact_ids": [Command.set(orders.mapped("contact_id").ids)],
            "link_until": fields.Date.today(self) + timedelta(days=DAYS),
            "with_document": about == "document",
        }  # fmt: skip
        if len(orders) == 1:
            text = orders._in_their_language()._email_text(about)
            found |= {"subject": text["subject"], "body": text["body_html"]}
        return {**values, **{name: found[name] for name in found if name in fields_list}}

    def _compute_display_name(self) -> None:
        for wizard in self:
            names = ", ".join(wizard.order_ids.mapped("name"))
            wizard.display_name = _("Send {order}", order=names)

    def action_send(self) -> dict[str, Any]:
        """Email it to each of them, and mark a draft as asked."""
        self.ensure_one()
        orders = self.order_ids
        orders.check_access("write")
        if not orders or not (self.contact_ids or self.many):
            raise UserError(_("Choose who gets it."))
        people = orders.mapped("contact_id") if self.many else self.contact_ids
        without = people.filtered(lambda contact: not contact.email)
        if without:
            raise UserError(_("{name} has no email address. Add one, or mark the request as "
                              "asked.", name=without[0].name))  # fmt: skip
        if self.with_link and (not self.link_until or self.link_until < fields.Date.today(self)):
            raise UserError(_("Say until when the link works."))
        orders._check_sendable()
        orders.filtered(lambda order: order.state == "draft").action_mark_asked()
        written = bool(html_to_text(self.body or "").strip())
        for order in orders:
            for contact in order.contact_id if self.many else self.contact_ids:
                self._send_one(order, contact, written)
        return {"type": "close"}

    @api.private
    def _send_one(self, order: Any, contact: Any, written: bool) -> None:
        lang = contact.sudo().lang_id.code or self.env.lang
        own, link = order.with_context(lang=lang), None
        text = own._email_text(self.about, contact)
        body = self.body if written else text["body_html"]
        subject = self.subject if self.subject and not self.many else text["subject"]
        order._subscribe({order.id: contact.ids})
        if self.with_link:
            until = datetime.combine(self.link_until, time(23, 59, 59))
            link, address = order._link_issue(contact, until, lang)
            label = _for(lang, "Answer online") if order.state != "ordered" else _for(
                lang, "Read it online")  # fmt: skip
            body += link._button(address, label)
        files = [own._print()] if self.with_document else []
        message = order._message_post(
            body_html=body, subject=subject, message_type="email", recipient_ids=contact.ids,
            notify_followers=False, attachments=[(name, content) for content, name in files],
        )  # fmt: skip
        if link:
            link._sent_with(message)

    @view(id="send_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("action_send", string="Send", class_="md-primary")),
            ui.sheet(
                ui.group(
                    ui.field("order_ids", invisible=True), ui.field("about", invisible=True),
                    ui.field("many", invisible=True),
                    ui.field("contact_ids", widget="many2many_tags", readonly="many"),
                    ui.field("subject", invisible="many"),
                    ui.field("body"),
                    ui.field("with_link"), ui.field("link_until", invisible="not with_link"),
                    ui.field("with_document"),
                    name="send",
                ),
            ),
            string="Send", create=False, delete=False,
        )  # fmt: skip


class PurchasingOrderSend(models.Model):
    _inherit = "purchasing.order"

    @api.private
    def _in_their_language(self) -> Any:
        return self.with_context(lang=self.contact_id.sudo().lang_id.code or self.env.lang)

    @api.private
    def _email_text(self, about: str = "document", contact: Any = None) -> dict[str, str]:
        """Subject and body of the email to the supplier, in the language of the context."""
        more = ""
        if about == "late":
            text = _("We are still waiting for this from our order {name}. When will it come?",
                     name=self.name)  # fmt: skip
            more = "".join(
                f"<li>{escape(f'{line.quantity_missing:g} {line.unit_id.name or str()}'.strip())} "
                f"{escape(line._short())}"
                + (
                    f" ({escape(format_field(line, 'expected_date'))})"
                    if line.expected_date
                    else ""
                )
                + "</li>"
                for line in self._missing_lines().filtered("is_late") or self._missing_lines()
            )
            more = f"<ul>{more}</ul>"
        elif self.state == "ordered":
            text = _("Please find our order {name} of {total}. Tell us when it will come.",
                     name=self.name, total=self._money(self.total))  # fmt: skip
        else:
            text = _("What do you ask for what is on our request {name}, and how soon can you "
                     "deliver it?", name=self.name)  # fmt: skip
            if self.answer_until:
                text += " " + _("Please answer by {day}.", day=format_field(self, "answer_until"))
        dear = _("Dear {name},", name=(contact or self.contact_id).name)
        regards = _("Kind regards,")
        return {
            "subject": f"{self.company_id.name}: {self._title()}",
            "body_html": f"<p>{escape(dear)}</p><p>{escape(text)}</p>{more}"
                         f"<p>{escape(regards)}<br>{escape(self.env.user.name)}</p>",
        }  # fmt: skip

    @api.private
    def _check_sendable(self) -> None:
        for order in self:
            if order.state not in ("draft", "asked", "answered", "ordered"):
                raise UserError(_("Use “Change” to make a new version first."))
            if not order._printed().filtered(lambda line: line.kind == "product"):
                raise UserError(_("{order} has no products.", order=order.name))

    @api.batch_action("Send", icon="mail", sequence=3)
    def action_send(self) -> dict[str, Any]:
        """Write to the suppliers of these requests or orders."""
        return self._send_action("document")

    @api.batch_action("Ask about late deliveries", icon="clock", sequence=7)
    def action_ask_late(self) -> dict[str, Any]:
        """Ask the suppliers when what is still to come will be here."""
        if not all(order._missing_lines() for order in self):
            raise UserError(_("Nothing is still to come."))
        return self._send_action("late")

    @api.private
    def _send_action(self, about: str) -> dict[str, Any]:
        self.check_access("write")
        self._check_sendable()
        action = self.env["sys.action"].load_action("purchasing.action_send")
        return {**action, "context": {"order_ids": self.ids, "about": about}}

    def action_open_online(self) -> dict[str, Any]:
        """The supplier's page, with a new link: its address can be sent by any other way."""
        self.ensure_one()
        self.check_access("write")
        if self.state not in ("asked", "answered", "ordered"):
            raise UserError(_("Mark it as asked first: a supplier sees no drafts."))
        until = datetime.combine(fields.Date.today(self) + timedelta(days=DAYS), time(23, 59, 59))
        _link, address = self._link_issue(self.contact_id, until,
                                          self.contact_id.sudo().lang_id.code)  # fmt: skip
        return {"type": "url", "url": address, "target": "new"}
