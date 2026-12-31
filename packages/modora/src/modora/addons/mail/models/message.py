# SPDX-License-Identifier: Apache-2.0
"""Messages of record threads, and sending them as email (in jobs)."""

from __future__ import annotations

import email.utils
import logging
import mimetypes
import socket
from datetime import UTC
from email.message import EmailMessage
from typing import Any

import sqlalchemy as sa

from modora import _, ui, view
from modora.addons.base.models.sys_privacy import scrub
from modora.addons.mail.models.route import reply_address
from modora.addons.mail.models.thread import MESSAGE_TYPES
from modora.addons.mail.transport import deliver
from modora.orm import api, fields, models
from modora.tools.html import html_to_text

_logger = logging.getLogger(__name__)

EMAIL_STATES = [("outgoing", "Outgoing"), ("sent", "Sent"), ("failed", "Failed")]


def _default_author(model: Any) -> int:
    return model.env.uid


class MailMessage(models.Model):
    _name = "mail.message"
    _description = "Message"
    _order = "date desc, id desc"
    _rec_name = "subject"

    res_model = fields.Char(string="Model", required=True, index=True)
    res_id = fields.Integer(string="Record", required=True, index=True)
    record_name = fields.Char(string="Record name")
    message_type = fields.Selection(MESSAGE_TYPES, default="comment", required=True)
    date = fields.Datetime(default=fields.Datetime.now, required=True)
    subject = fields.Char()
    body = fields.Html()
    author_id = fields.Many2one("auth.user", string="Author", default=_default_author,
                                ondelete="set null")  # fmt: skip
    email_from = fields.Char(help="Sender address (default: the author's, else the system's).")
    email_to = fields.Char(help="More recipient addresses, comma-separated.")
    recipient_ids = fields.Many2many("contact.contact", string="Recipients")
    attachment_ids = fields.Many2many("sys.attachment", string="Attachments")
    email_state = fields.Selection(EMAIL_STATES, string="Email")
    email_error = fields.Text(readonly=True)
    message_id = fields.Char(string="Message-ID", readonly=True, copy=False, index=True)
    deleted_date = fields.Datetime("Deleted", readonly=True, copy=False,
                                   help="When its author took it back: only its place stays.")  # fmt: skip
    change_ids = fields.One2many("mail.message.change", "message_id", string="Changes")

    _thread_idx = models.Index("res_model", "res_id")

    @api.private
    def _emailed(self) -> bool:
        """Whether others have the message by email, or are about to."""
        self.ensure_one()
        return self.message_type == "email" or self.email_state in ("outgoing", "sent")

    def _compute_display_name(self) -> None:
        for message in self:
            message.display_name = message.subject or message.record_name or f"#{message.id}"

    # ------------------------------------------------------------ email
    @api.private
    def _addresses(self) -> list[str]:
        self.ensure_one()
        addresses = [
            email.utils.formataddr((contact.name or "", contact.email))
            for contact in self.recipient_ids
            if contact.email
        ]
        extra = [a.strip() for a in (self.email_to or "").split(",") if a.strip()]
        return list(dict.fromkeys([*addresses, *extra]))

    @api.private
    def _sender(self) -> str:
        self.ensure_one()
        if self.email_from:
            return self.email_from
        author = self.author_id
        if author.email:
            return email.utils.formataddr((author.name or "", author.email))
        return self._default_sender()

    @api.private
    def _default_sender(self) -> str:
        """The system's sender: ``mail.default_from``, else the company's address."""
        default = self.env["sys.config"].sudo().get_param("mail.default_from")
        if default:
            return default
        company = self.env.company
        if company and company.email:
            return email.utils.formataddr((company.name, company.email))
        return f"noreply@{socket.getfqdn() or 'localhost'}"

    @api.private
    def _build_email(self) -> EmailMessage:
        """The email of one message: HTML with a text alternative, and the attachments."""
        self.ensure_one()
        msg = EmailMessage()
        msg["From"] = self._sender()
        msg["To"] = ", ".join(self._addresses())
        msg["Subject"] = self.subject or self.record_name or "Message"
        msg["Date"] = email.utils.format_datetime(
            (self.date or fields.Datetime.now()).replace(tzinfo=UTC)
        )
        domain = (msg["From"].rsplit("@", 1)[-1].strip("> ") or "localhost").lower()
        msg["Message-ID"] = self.message_id or email.utils.make_msgid(domain=domain)
        reply_to = reply_address(self.env, self.res_model, self.res_id)
        if reply_to:
            msg["Reply-To"] = email.utils.formataddr((self.record_name or "", reply_to))
        body = self.env["mail.link"]._with_addresses(self, self.body or "")
        msg.set_content(html_to_text(body) or " ")
        msg.add_alternative(f"<!doctype html><html><body>{body}</body></html>", subtype="html")
        for attachment in self.attachment_ids:
            content = attachment.content or b""
            mimetype = attachment.mimetype or mimetypes.guess_type(attachment.name or "")[0]
            maintype, _, subtype = (mimetype or "application/octet-stream").partition("/")
            msg.add_attachment(
                content, maintype=maintype, subtype=subtype or "octet-stream",
                filename=attachment.name or "attachment",
            )  # fmt: skip
        return msg

    @api.model
    @api.private
    def _test_email(self, address: str) -> EmailMessage:
        """An email that only shows that emails arrive."""
        msg = EmailMessage()
        msg["From"], msg["To"] = self._default_sender(), address
        msg["Subject"] = _("Test email from Modora")
        msg["Date"] = email.utils.format_datetime(fields.Datetime.now().replace(tzinfo=UTC))
        domain = (msg["From"].rsplit("@", 1)[-1].strip("> ") or "localhost").lower()
        msg["Message-ID"] = email.utils.make_msgid(domain=domain)
        msg.set_content(_("Emails from Modora arrive. There is nothing to do.") + "\n")
        return msg

    @api.private
    def _send(self) -> int:
        """Send the outgoing messages as email (a job); returns how many were sent.

        A failure is retried by the job queue; on the job's last attempt the message is
        marked ``failed`` with the error instead.
        """
        sent = 0
        final = bool(self.env.context.get("job_final_attempt", True))
        for message in self.sudo():
            if message.email_state != "outgoing":
                continue
            if not message._addresses():
                message.write({"email_state": "failed", "email_error": "No recipient address."})
                continue
            built = message._build_email()
            try:
                deliver(self.env, built)
            except Exception as exc:
                if not final:
                    raise
                _logger.warning("sending message %s failed: %s", message.id, exc)
                message.write({"email_state": "failed", "email_error": str(exc)})
                self.env.cr.checkpoint()
                continue
            message.write(
                {"email_state": "sent", "email_error": False, "message_id": built["Message-ID"]}
            )
            self.env["mail.link"]._forget_addresses(message)
            self.env.cr.checkpoint()
            sent += 1
        self._notify_sent()
        return sent

    @api.private
    def _notify_sent(self) -> None:
        bus = self.env["sys.bus"].sudo()
        from modora.addons.mail.models.thread import thread_channel

        for message in self.sudo():
            bus._send(thread_channel(message.res_model, message.res_id),
                      "mail.message/changed", {"id": message.id})  # fmt: skip

    def retry_send(self) -> bool:
        """Send failed messages again."""
        failed = self.filtered(lambda m: m.email_state == "failed")
        failed.write({"email_state": "outgoing", "email_error": False})
        for message in failed:
            message.sudo().with_delay(queue="mail", priority=20, description="Send email")._send()
        return True

    @view(id="message_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("date"), ui.field("record_name"), ui.field("subject"),
            ui.field("author_id"), ui.field("message_type"),
            ui.field("email_state", widget="badge"), create=False,
        )  # fmt: skip

    @view(id="message_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("retry_send", string="Send again",
                                invisible="email_state != 'failed'")),
            ui.sheet(
                ui.group(
                    ui.group(ui.field("subject"), ui.field("res_model"), ui.field("res_id"),
                             ui.field("record_name"), ui.field("message_type"), name="message"),
                    ui.group(ui.field("date"), ui.field("author_id"), ui.field("email_from"),
                             ui.field("email_to"), ui.field("email_state"),
                             ui.field("message_id"),
                             ui.field("deleted_date", invisible="not deleted_date"), name="email"),
                ),
                ui.notebook(
                    ui.page("Body", ui.field("body", nolabel=True), name="body"),
                    ui.page("Recipients", ui.field("recipient_ids", widget="many2many_tags",
                                                   nolabel=True), name="recipients"),
                    ui.page("Attachments", ui.field("attachment_ids", widget="many2many_tags",
                                                    nolabel=True), name="attachments"),
                    ui.page("Error", ui.field("email_error", nolabel=True), name="error"),
                ),
            ),
            create=False,
        )  # fmt: skip

    @view(id="message_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("subject"), ui.field("record_name"), ui.field("res_model"),
            ui.filter("outgoing", "Outgoing", domain=[("email_state", "=", "outgoing")]),
            ui.filter("failed", "Failed", domain=[("email_state", "=", "failed")]),
            ui.group_by("message_type"), ui.group_by("email_state"),
        )  # fmt: skip

    @api.private
    def _erase_references(self, model_name: str, ids: list[int], texts: list[str]) -> None:
        """Erased contacts: their names, addresses and numbers leave every message (one
        statement); the messages stay, addressed to the anonymous contact."""
        if model_name == "contact.contact":
            table = self._sa_table
            columns = ["email_from", "email_to", "subject", "body", "record_name"]
            scrub(self.env.cr, table, columns, texts, sa.true())
