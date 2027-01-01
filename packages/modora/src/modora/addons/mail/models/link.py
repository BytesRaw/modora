# SPDX-License-Identifier: Apache-2.0
"""Private links: one record for one person, without an account (ARCHITECTURE §5.10).

A model that inherits ``mail.link.mixin`` says what the page of a link shows and what can be done
on it::

    link = order._link_issue(contact, expires=until)
    order._message_post(body_html=text + link._button("Read it online"), …)

A link is a random token of 256 bits, of which the database keeps a digest. The address itself is
known when the link is made and in the email it goes out with: until that is sent it waits in
``pending``, and the message of the record has a placeholder in its place.
"""

from __future__ import annotations

import base64
import secrets
from datetime import datetime, timedelta
from email.utils import formataddr
from html import escape
from typing import Any

from modora import _, _for, ui, view
from modora.addons.base.models.auth_account import database_suffix
from modora.addons.base.models.sys_session import token_hash
from modora.exceptions import UserError
from modora.orm import api, fields, models
from modora.tools.html import text_to_html
from modora.tools.images import image_info

MAX_TEXT = 4000
"""Of what somebody types on a page."""
LIFETIME = timedelta(days=30)
"""How long a link works when nobody says until when."""
KEPT = timedelta(days=365)
"""How long a link that ended is still listed."""


class MailLink(models.Model):
    _name = "mail.link"
    _description = "Private link"
    _order = "id desc"

    res_model = fields.Char(string="Model", required=True, readonly=True)
    res_id = fields.Integer(string="Record id", required=True, readonly=True)
    record_name = fields.Char(string="Record", readonly=True)
    contact_id = fields.Many2one("contact.contact", string="For", ondelete="cascade", index=True,
                                 readonly=True)  # fmt: skip
    company_id = fields.Many2one("org.company", string="Company", ondelete="cascade",
                                 readonly=True, help="That of the record.")  # fmt: skip
    lang = fields.Char(string="Language", readonly=True)
    token_hash = fields.Char(private=True, required=True, copy=False)
    pending = fields.Json(private=True, copy=False)
    message_id = fields.Many2one("mail.message", string="Sent with", ondelete="set null",
                                 index=True, readonly=True)  # fmt: skip
    expires = fields.Datetime(string="Works until", required=True, readonly=True)
    withdrawn = fields.Datetime(string="Withdrawn on", readonly=True)
    open_count = fields.Integer(string="Opened (times)", readonly=True)
    first_opened = fields.Datetime(string="First opened", readonly=True)
    last_opened = fields.Datetime(string="Last opened", readonly=True)
    works = fields.Boolean(compute="_compute_works", search="_search_works")

    _token_unique = models.UniqueIndex("token_hash")
    _record_idx = models.Index("res_model", "res_id")

    def _compute_display_name(self) -> None:
        for link in self:
            link.display_name = link.contact_id.name or link.record_name or f"#{link.id}"

    @api.depends("expires", "withdrawn")
    def _compute_works(self) -> None:
        now = fields.Datetime.now()
        for link in self:
            link.works = bool(link.expires and link.expires > now and not link.withdrawn)

    def _search_works(self, operator: str, value: Any) -> list[Any]:
        if operator not in ("=", "!="):
            raise ValueError(f"works: operator {operator!r} is not supported")
        now = fields.Datetime.now()
        if bool(value) == (operator == "="):
            return [("withdrawn", "=", False), ("expires", ">", now)]
        return ["|", ("withdrawn", "!=", False), ("expires", "<=", now)]

    # ------------------------------------------------------------ issuing
    @api.model
    @api.private
    def _issue(self, record: Any, contact: Any, expires: datetime | None,
               lang: str | None) -> tuple[Any, str]:  # fmt: skip
        """A new link to ``record`` and its address, which nobody can look up again."""
        record.ensure_one()
        token = secrets.token_urlsafe(32)
        link = self.sudo().create({
            "res_model": record._name, "res_id": record.id, "record_name": record.display_name,
            "contact_id": contact.id if contact else False, "token_hash": token_hash(token),
            "company_id": record.company_id.id if "company_id" in record._fields else False,
            "lang": lang or self.env.lang or False,
            "expires": expires or fields.Datetime.now() + LIFETIME,
        })  # fmt: skip
        return link, f"{self.env.user._base_url()}/link/{token}{database_suffix()}"

    @api.private
    def _button(self, address: str, label: str) -> str:
        """The button of an email that opens ``address``. What is stored names the link only;
        :meth:`_sent_with` says which message it goes out with."""
        self.ensure_one()
        shown = f"{address.partition('/link/')[0]}/link/{self.id}"
        self.pending = {"shown": shown, "address": address}
        return (
            f'<p><a href="{escape(shown)}" style="display:inline-block;padding:10px 18px;'
            'border-radius:6px;background-color:#1F3A5F;color:#ffffff;text-decoration:none">'
            f"{escape(label)}</a></p>"
        )

    @api.private
    def _sent_with(self, message: Any) -> None:
        self.write({"message_id": message.id})

    @api.model
    @api.private
    def _with_addresses(self, message: Any, body: str) -> str:
        """The body of an email with the addresses its links wait with."""
        for link in self.sudo().search([("message_id", "=", message.id)]):
            if link.pending:
                shown = f'href="{escape(link.pending["shown"])}"'
                body = body.replace(shown, f'href="{escape(link.pending["address"])}"')
        return body

    @api.model
    @api.private
    def _forget_addresses(self, message: Any) -> None:
        links = self.sudo().search([("message_id", "=", message.id)]).filtered("pending")
        if links:
            links.write({"pending": False})

    # ------------------------------------------------------------ use
    @api.model
    @api.private
    def _find(self, token: str) -> tuple[Any, Any]:
        """The working link of ``token`` and its record, as the page sees it: with all rights,
        in the language of the link and the company of the record. Both are empty when the link
        is unknown, expired or withdrawn, and nobody is told which."""
        none = self.sudo().browse(), None
        if not isinstance(token, str) or not 20 <= len(token) <= 100:
            return none
        link = self.sudo().search([("token_hash", "=", token_hash(token))], limit=1)
        if not link.works or link.res_model not in self.env:
            return none
        record = self.env[link.res_model].sudo().browse(link.res_id).exists()
        if not record or "_link_page" not in dir(record):
            return none
        record = record.with_context(lang=link.lang or None)
        if "company_id" in record._fields and record.company_id:
            record = record.with_company(record.company_id)
        return link.with_env(record.env), record

    @api.private
    def _opened(self, record: Any) -> None:
        """Count a visit; the first one is told to those who follow the record."""
        self.ensure_one()
        now = fields.Datetime.now()
        first = not self.open_count
        values: dict[str, Any] = {"open_count": self.open_count + 1, "last_opened": now}
        if first:
            values["first_opened"] = now
        self.write(values)
        if first:
            who = self.contact_id.name
            text = _("The private link for {name} was opened.", name=who) if who else _(
                "The private link was opened.")  # fmt: skip
            record._message_log_many({record.id: f"<p>{escape(text)}</p>"})

    def action_withdraw(self) -> bool:
        """The links stop working at once."""
        self.check_access("read")  # who sees a link may end it
        working = self.sudo().filtered("works")
        if working:
            working.write({"withdrawn": fields.Datetime.now(), "pending": False})
        return True

    @api.private
    def _gc(self) -> int:
        """Links that ended a year ago (a daily job)."""
        old = self.sudo().search([("expires", "<", fields.Datetime.now() - KEPT)])
        old.unlink()
        return len(old)

    # ------------------------------------------------------------ views
    @view(id="link_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("contact_id"), ui.field("record_name"), ui.field("create_date", string="Made"),
            ui.field("create_uid", string="By", optional="hide"), ui.field("expires"),
            ui.field("open_count"), ui.field("last_opened"),
            ui.field("withdrawn", optional="hide"), ui.field("works"),
            ui.button("action_withdraw", string="Withdraw", invisible="not works",
                      confirm="The link stops working at once. Withdraw it?"),
            create=False, delete=False,
        )  # fmt: skip

    @view(id="link_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("contact_id"), ui.field("record_name"),
            ui.filter("working", "Working", domain=[("works", "=", True)]),
        )  # fmt: skip


class MailLinkMixin(models.AbstractModel):
    """Records with a page of their own for people without an account. The three ``_link_…``
    hooks run with all rights, for this record only, in the language of the link. A form lists
    the links with an action on ``mail.link`` for its model, whose domain has ``active_id``."""

    _name = "mail.link.mixin"
    _description = "Record with private links"

    link_count = fields.Integer(string="Private links", compute="_compute_link_count")

    def _compute_link_count(self) -> None:
        links = self.env["mail.link"]  # those the user finds when they open the list
        rows = links.read_group(
            [("res_model", "=", self._name), ("res_id", "in", self.ids), ("works", "=", True)],
            ["res_id"],
        ) if self.ids else []  # fmt: skip
        counts = {row["res_id"]: row["__count"] for row in rows}
        for record in self:
            record.link_count = counts.get(record.id, 0)

    @api.private
    def _link_issue(self, contact: Any = None, expires: datetime | None = None,
                    lang: str | None = None) -> tuple[Any, str]:  # fmt: skip
        """A new link for ``contact``, and its address. Who may write the record gives it."""
        self.check_access("write")
        return self.env["mail.link"]._issue(self, contact, expires, lang)

    @api.private
    def _links(self) -> Any:
        """The links of these records that work."""
        return self.env["mail.link"].sudo().search(
            [("res_model", "=", self._name), ("res_id", "in", self.ids), ("works", "=", True)]
        )  # fmt: skip

    def action_withdraw_links(self) -> bool:
        """All private links of these records stop working at once."""
        self.check_access("write")
        self._links().action_withdraw()
        return True

    def write(self, vals: Any) -> bool:
        result = super().write(vals)
        if "company_id" in vals:  # who sees the records of that company sees their links
            links = self.env["mail.link"].sudo()
            links.search(
                [("res_model", "=", self._name), ("res_id", "in", self.ids)]
            ).write({"company_id": vals["company_id"]})  # fmt: skip
        return result

    def unlink(self) -> bool:
        links = self.env["mail.link"].sudo().search(
            [("res_model", "=", self._name), ("res_id", "in", self.ids)]
        )  # fmt: skip
        result = super().unlink()
        links.unlink()
        return result

    # ------------------------------------------------------------ parts of a page
    @api.private
    def _link_head(self) -> str:
        """The logo and the name of the company, on top of a page."""
        company, logo = self.company_id, ""  # type: ignore[attr-defined]
        if company.logo and (info := image_info(company.logo)):
            data = base64.b64encode(company.logo).decode()
            logo = f'<img src="data:{info.mimetype};base64,{data}" alt="">'
        return (
            f'<div class="head"><div>{logo or f"<b>{escape(company.name)}</b>"}</div>'
            f'<div class="soft">{escape(company.name) if logo else ""}</div></div>'
        )

    @api.private
    def _link_ask_form(self, visit: Any) -> str:
        """The part of the page where somebody asks a question (action ``ask``)."""
        message = escape(visit.values.get("message", "")[:MAX_TEXT])
        return (
            f'<div class="sheet"><h2>{escape(_("Questions?"))}</h2>'
            f'<form method="post" action="{escape(visit.address)}">'
            '<input type="hidden" name="action" value="ask">'
            f'<label for="message">{escape(_("Your message"))}</label>'
            f'<textarea id="message" name="message" maxlength="{MAX_TEXT}" required>{message}'
            f'</textarea><button class="quiet">{escape(_("Send"))}</button></form></div>'
        )

    @api.private
    def _link_staff(self) -> Any:
        """The user who looks after this record: told what happens on its page."""
        users = self.env["auth.user"]
        return self["user_id"] if "user_id" in self._fields else users

    @api.private
    def _link_lang(self) -> str | None:
        """The language of who reads the record here, not that of the visitor."""
        return self._link_staff().lang or None

    @api.private
    def _link_sender(self) -> str | None:
        """Emails about a record come from who looks after it."""
        user = self._link_staff().sudo()
        return formataddr((user.name or "", user.email)) if user.email else None

    @api.private
    def _link_tell(self, text: str, visit: Any, attachments: Any = ()) -> None:
        """Log what a visitor did, and tell who looks after the record."""
        who = visit.link.contact_id.name or _("Somebody with the private link")
        self._message_post(  # type: ignore[attr-defined]
            body_html=f"<p><strong>{escape(who)}</strong></p>{text}", message_type="notification",
            mention_ids=self._link_staff().ids, attachments=attachments,
        )  # fmt: skip

    @api.private
    def _link_asked(self, message: str, visit: Any) -> str:
        message = message.strip()[:MAX_TEXT]
        if not message:
            raise UserError(_("Write your question first."))
        self._link_tell(text_to_html(message), visit)
        return _("Thank you. We have your message and will answer you soon.")

    # ------------------------------------------------------------ hooks
    @api.private
    def _link_page(self, visit: Any) -> str:
        """The content of the page as HTML, every value escaped (``visit``: a
        :class:`~modora.addons.mail.controllers.link.Visit`)."""
        raise NotImplementedError

    @api.private
    def _link_title(self) -> str:
        """The title of the page."""
        return self.display_name

    @api.private
    def _link_document(self) -> tuple[bytes, str] | None:
        """The PDF of the page and its file name; ``None``: it has none."""
        return None

    @api.private
    def _link_action(self, name: str, values: dict[str, str], visit: Any) -> str:
        """Do what somebody sent from the page and return what to tell them. A
        :class:`~modora.exceptions.UserError` is shown on the page with nothing done."""
        if name == "ask":
            return self._link_asked(values.get("message", ""), visit)
        raise UserError(_("This cannot be done."))


def html_lines(text: Any) -> str:
    return escape(text or "").replace("\n", "<br>")


def html_paragraph(text: Any) -> str:
    return f'<p class="text">{escape(text)}</p>' if text else ""


def withdrawn_text(lang: str | None) -> tuple[str, str]:
    """What an address that opens nothing answers, whatever the reason."""
    return (
        _for(lang, "This link does not work"),
        _for(lang, "It may have expired or been withdrawn. Ask whoever sent it to you for a "
                   "new one."),
    )  # fmt: skip
