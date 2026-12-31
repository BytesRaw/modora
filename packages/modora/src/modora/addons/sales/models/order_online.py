# SPDX-License-Identifier: Apache-2.0
"""What customers do through their private link: read, choose, ask, sign and decline.

The hooks run with all rights for one order (``mail.link.mixin``), so each of them says itself
what is allowed. What is signed is what was on the screen: the page sends back its version, its
total and its options, and nothing is signed when any of them is another by then.
"""

from __future__ import annotations

import base64
import binascii
from html import escape
from typing import Any

from modora import _, _for
from modora.exceptions import UserError
from modora.orm import api, fields, models
from modora.tools.formatting import format_field
from modora.tools.html import text_to_html
from modora.tools.images import image_info

MAX_DRAWING = 200_000
MAX_TEXT = 4000
PNG = "data:image/png;base64,"
PAD = """
(function(){
document.querySelectorAll('form[data-choose] input').forEach(function(i){
i.addEventListener('change',function(){i.form.submit()})});
document.querySelectorAll('form[data-choose] button').forEach(function(b){b.hidden=true});
var pad=document.querySelector('canvas');if(!pad)return;
var box=document.getElementById('pad'),out=document.getElementById('drawing');box.hidden=false;
var ink=pad.getContext('2d'),on=false,used=false;
function fit(){var r=pad.getBoundingClientRect(),s=Math.min(window.devicePixelRatio||1,2);
pad.width=r.width*s;pad.height=r.height*s;ink.scale(s,s);ink.lineWidth=2;ink.lineCap='round';
ink.lineJoin='round';ink.strokeStyle='#14213d';used=false;out.value=''}
function at(e){var r=pad.getBoundingClientRect();return[e.clientX-r.left,e.clientY-r.top]}
pad.addEventListener('pointerdown',function(e){on=used=true;pad.setPointerCapture(e.pointerId);
var p=at(e);ink.beginPath();ink.moveTo(p[0],p[1]);ink.lineTo(p[0]+.1,p[1]);ink.stroke()});
pad.addEventListener('pointermove',function(e){if(!on)return;var p=at(e);ink.lineTo(p[0],p[1]);
ink.stroke()});
['pointerup','pointercancel'].forEach(function(n){pad.addEventListener(n,function(){on=false;
if(used)out.value=pad.toDataURL('image/png')})});
document.getElementById('again').addEventListener('click',fit);fit();
})();
"""


class SalesOrderOnline(models.Model):
    _inherit = "sales.order"

    signature_ids = fields.One2many("sales.signature", "order_id", string="Signatures",
                                    readonly=True)  # fmt: skip
    is_signed = fields.Boolean(string="Signed", compute="_compute_is_signed", store=True,
                               help="The customer signed this version online.")  # fmt: skip

    @api.depends("signature_ids.version", "version")
    def _compute_is_signed(self) -> None:
        for order in self:
            order.is_signed = bool(order._signature())

    @api.private
    def _signature(self) -> Any:
        """The signature of the version there is now."""
        return self.sudo().signature_ids.filtered(lambda s: s.version == self.version)

    def unlink(self) -> bool:
        for order in self:
            if order.sudo().signature_ids:
                raise UserError(_("{order} was signed by the customer and stays.",
                                  order=order.name))  # fmt: skip
        return super().unlink()

    # ------------------------------------------------------------ the document
    @api.private
    def _print(self) -> tuple[bytes, str]:
        """The order as it would be printed now."""
        action = self.env["sys.action"]._by_report("sales.report_order")
        content, name, _mimetype = action._render_report(self.ids, "pdf")
        return content, name

    @api.private
    def _document(self) -> tuple[bytes, str]:
        """The printed order: once signed, the document that was signed."""
        signature = self._signature()
        if signature and signature.checksum and self.state == "confirmed":
            return signature.document, signature.document_name
        return self._print()

    @api.private
    def _page(self) -> list[Any]:
        from modora import report

        parts, signature = super()._page(), self._signature()  # type: ignore[misc]
        if not signature or self.state != "confirmed":
            return parts
        when = format_field(signature, "date")
        return [
            *parts,
            report.spacer(6),
            report.image(signature.drawing, 50) if signature.drawing else None,
            report.text(_("Signed by {name} on {date}", name=signature.name, date=when), bold=True),
            report.text(_("Signed online from {address} with a private link.", address=signature.ip),
                        size=8, muted=True),
        ]  # fmt: skip

    # ------------------------------------------------------------ the page
    @api.private
    def _link_title(self) -> str:
        return self._title()

    @api.private
    def _link_document(self) -> tuple[bytes, str] | None:
        return self._document() if self.state in ("sent", "confirmed", "declined") else None

    @api.private
    def _can_sign(self) -> bool:
        return self.state == "sent" and not self.is_expired

    @api.private
    def _link_page(self, visit: Any) -> str:
        company = self.company_id
        logo = ""
        if company.logo and (info := image_info(company.logo)):
            data = base64.b64encode(company.logo).decode()
            logo = f'<img src="data:{info.mimetype};base64,{data}" alt="">'
        head = (
            f'<div class="head"><div>{logo or f"<b>{escape(company.name)}</b>"}</div>'
            f'<div class="soft">{escape(company.name) if logo else ""}</div></div>'
        )
        if self.state in ("draft", "cancelled"):
            text = _("A new version of this quotation is being prepared. You will hear from us.") \
                if self.state == "draft" else _("This quotation was withdrawn.")  # fmt: skip
            return (
                f'<div class="sheet">{head}<h1>{escape(self.name)}</h1>'
                f"<p>{escape(text)}</p></div>{self._ask_html(visit)}"
            )
        visit.script = PAD
        facts = ["date", "valid_until" if self.state != "confirmed" else "date_confirmed",
                 "user_id", "customer_reference"]  # fmt: skip
        listed = "".join(
            f"<dt>{escape(self._label_of(name))}</dt><dd>{escape(format_field(self, name))}</dd>"
            for name in facts if self[name]
        )  # fmt: skip
        return (
            f'<div class="sheet">{head}<h1>{escape(self._title())}</h1>'
            f'<p class="soft">{escape(self.contact_id.display_name)}</p>{self._state_html()}'
            f'<dl class="facts">{listed}</dl>'
            f"{_paragraph(self.intro)}{self._lines_html()}{self._totals_html()}"
            f"{self._options_html(visit)}{_paragraph(self.terms)}"
            f'<p><a class="button quiet" href="{escape(visit.document)}">'
            f"{escape(_('Open as PDF'))}</a></p></div>"
            f"{self._sign_html(visit) if self._can_sign() else ''}{self._ask_html(visit)}"
        )

    @api.private
    def _label_of(self, name: str) -> str:
        labels = {
            "date": _("Date"), "valid_until": _("Valid until"), "date_confirmed": _("Ordered on"),
            "user_id": _("Your contact"), "customer_reference": _("Your reference"),
        }  # fmt: skip
        return labels[name]

    @api.private
    def _state_html(self) -> str:
        signature = self._signature()
        if self.state == "confirmed" and signature:
            text = _("Signed by {name} on {date}", name=signature.name,
                     date=format_field(signature, "date"))  # fmt: skip
        elif self.state == "confirmed":
            text = _("This is ordered. Thank you.")
        elif self.state == "declined":
            text = _("You declined this quotation.")
        elif self.is_expired:
            text = _("This quotation has expired. Ask us for a new one below.")
        else:
            return ""
        return f'<p class="told">{escape(text)}</p>'

    @api.private
    def _lines_html(self) -> str:
        money, rows = self._money, []
        for line in self._printed()[0]:
            text = _lines(line.description)
            if line.kind == "section":
                rows.append(
                    f'<tr class="section"><td colspan="2">{text}</td><td class="wide"></td>'
                    f'<td class="num">{escape(money(self._section_total(line)))}</td></tr>'
                )
            elif line.kind == "note":
                rows.append(
                    f'<tr class="note"><td colspan="3">{text}</td><td class="wide"></td></tr>'
                )
            else:
                name = escape(line.product_id.name or "")
                about = f"<small>{text}</small>" if name and text else text
                rows.append(
                    f"<tr><td>{name}{about}</td>"
                    f'<td class="num">{escape(self._quantity(line))}</td>'
                    f'<td class="num wide">{escape(self._price(line))}</td>'
                    f'<td class="num">{escape(money(line.untaxed))}</td></tr>'
                )
        heads = (("", _("Description")), ("num", _("Quantity")), ("num wide", _("Price")),
                 ("num", _("Amount")))  # fmt: skip
        head = "".join(f'<th class="{kind}">{escape(text)}</th>' for kind, text in heads)
        return f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table>"

    @api.private
    def _quantity(self, line: Any) -> str:
        return f"{line.quantity or 0.0:g} {line.unit_id.name or ''}".strip()

    @api.private
    def _price(self, line: Any) -> str:
        price = self._money(line.price or 0.0)
        return f"{price} \u2212{line.discount:g}%" if line.discount else price

    @api.private
    def _totals_html(self) -> str:
        money = self._money
        rows = [(_("Without taxes"), self.untaxed), (_("Taxes"), self.tax_amount),
                (_("Total"), self.total)]  # fmt: skip
        return '<table class="totals">' + "".join(
            f'<tr><th>{escape(label)}</th><td class="num">{escape(money(amount))}</td></tr>'
            for label, amount in rows
        ) + "</table>"  # fmt: skip

    @api.private
    def _options(self) -> Any:
        return self.line_ids.filtered(lambda line: line.kind == "product" and line.optional)

    @api.private
    def _options_html(self, visit: Any) -> str:
        """The optional items, to tick while the quotation can be signed."""
        options, money = self._options(), self._money
        if not options or self.state != "sent":
            return ""
        closed = "" if self._can_sign() else " disabled"
        ticks = "".join(
            f'<label class="tick"><input type="checkbox" name="option_{line.id}" value="1"'
            f"{' checked' if line.chosen else ''}{closed}><span>{escape(line.product_id.name or '')}"
            f" \u00d7 {escape(self._quantity(line))}<small class=soft> {_lines(line.description)}</small>"
            f"</span><b>{escape(money(line.untaxed))}</b></label>"
            for line in options
        )  # fmt: skip
        return (
            f'<form method="post" action="{escape(visit.address)}" data-choose>'
            f'<input type="hidden" name="action" value="choose"><h2>{escape(_("Optional items"))}</h2>'
            f'<p class="soft">{escape(_("Tick what you would like as well."))}</p>{ticks}'
            f'<p><button class="quiet"{closed}>{escape(_("Update the total"))}</button></p></form>'
        )

    @api.private
    def _shown_values(self) -> dict[str, str]:
        """What the page shows, as it comes back with a signature."""
        return {
            "version": str(self.version), "total": f"{self.total:.6f}",
            "options": ",".join(str(i) for i in self._options().filtered("chosen").ids),
        }  # fmt: skip

    @api.private
    def _sign_html(self, visit: Any) -> str:
        given = visit.values
        hidden = "".join(
            f'<input type="hidden" name="{name}" value="{escape(value)}">'
            for name, value in self._shown_values().items()
        )
        text = _("By signing you order what is above for {total}.",
                 total=self._money(self.total))  # fmt: skip
        who = escape(given.get("name", "")[:200])
        reason = escape(given.get("reason", "")[:MAX_TEXT])
        to = escape(visit.address)
        return (
            f'<div class="sheet"><h2>{escape(_("Sign"))}</h2><p>{escape(text)}</p>'
            f'<form method="post" action="{to}"><input type="hidden" name="action" value="sign">'
            f'{hidden}<label for="name">{escape(_("Your full name"))}</label>'
            f'<input type="text" id="name" name="name" autocomplete="name" maxlength="200" '
            f'required value="{who}">'
            f'<div id="pad" hidden><label>{escape(_("Your signature (you may leave it out)"))}'
            '</label><canvas></canvas><input type="hidden" id="drawing" name="drawing">'
            f'<p><button type="button" class="quiet" id="again">{escape(_("Clear"))}</button></p>'
            f"</div><p><button>{escape(_('Sign and order'))}</button></p></form>"
            f'<details><summary>{escape(_("Decline"))}</summary><form method="post" action="{to}">'
            '<input type="hidden" name="action" value="decline">'
            f'<label for="reason">{escape(_("What did not suit you? (optional)"))}</label>'
            f'<textarea id="reason" name="reason" maxlength="{MAX_TEXT}">{reason}</textarea>'
            f'<button class="quiet">{escape(_("Decline the quotation"))}</button></form></details></div>'
        )

    @api.private
    def _ask_html(self, visit: Any) -> str:
        message = escape(visit.values.get("message", "")[:MAX_TEXT])
        return (
            f'<div class="sheet"><h2>{escape(_("Questions?"))}</h2>'
            f'<form method="post" action="{escape(visit.address)}">'
            '<input type="hidden" name="action" value="ask">'
            f'<label for="message">{escape(_("Your message"))}</label>'
            f'<textarea id="message" name="message" maxlength="{MAX_TEXT}" required>{message}'
            f'</textarea><button class="quiet">{escape(_("Send"))}</button></form></div>'
        )

    # ------------------------------------------------------------ what they send
    @api.private
    def _link_action(self, name: str, values: dict[str, str], visit: Any) -> str:
        if name == "ask":
            return self._asked(values.get("message", ""), visit)
        if name not in ("choose", "sign", "decline"):
            return super()._link_action(name, values, visit)  # type: ignore[misc]
        if self.state != "sent":
            raise UserError(_("This quotation changed in the meantime. Look at it again."))
        if name == "decline":
            return self._declined(values.get("reason", ""), visit)
        if self.is_expired:
            raise UserError(_("This quotation has expired. Ask us for a new one below."))
        return self._chosen(values) if name == "choose" else self._signed(values, visit)

    @api.private
    def _tell(self, text: str, visit: Any, attachments: Any = ()) -> None:
        """Log what a customer did, and tell the salesperson."""
        who = visit.link.contact_id.name or _("The customer")
        self._message_post(
            body_html=f"<p><strong>{escape(who)}</strong></p>{text}", message_type="notification",
            mention_ids=self.user_id.ids, attachments=attachments,
        )  # fmt: skip

    @api.private
    def _staff_lang(self) -> str | None:
        """The language of who reads the order here, not that of the customer."""
        return self.user_id.lang or None

    @api.private
    def _asked(self, message: str, visit: Any) -> str:
        message = message.strip()[:MAX_TEXT]
        if not message:
            raise UserError(_("Write your question first."))
        self._tell(text_to_html(message), visit)
        return _("Thank you. We have your message and will answer you soon.")

    @api.private
    def _chosen(self, values: dict[str, str]) -> str:
        for line in self._options():
            wanted = values.get(f"option_{line.id}") == "1"
            if wanted != bool(line.chosen):
                line.sudo().with_context(sales_open=True).write({"chosen": wanted})
        return _("The total is up to date.")

    @api.private
    def _declined(self, reason: str, visit: Any) -> str:
        reason = reason.strip()[:MAX_TEXT]
        self._put({"state": "declined", "decline_reason": reason or False})
        text = _for(self._staff_lang(), "Declined the quotation.")
        self._tell(f"<p>{escape(text)}</p>{text_to_html(reason) if reason else ''}", visit)
        return _("Thank you for telling us.")

    @api.private
    def _signed(self, values: dict[str, str], visit: Any) -> str:
        """Confirm the order and keep it as it was signed."""
        name = " ".join(values.get("name", "").split())[:200]
        if len(name) < 2:
            raise UserError(_("Write your full name to sign."))
        if {key: values.get(key, "") for key in self._shown_values()} != self._shown_values():
            raise UserError(_("This quotation changed in the meantime. Look at it again."))
        drawing = _drawing(values.get("drawing", ""))
        self._put({"state": "confirmed", "date_confirmed": fields.Date.today(self),
                   "decline_reason": False})  # fmt: skip
        signature = self.env["sales.signature"].sudo().create({
            "order_id": self.id, "version": self.version, "name": name, "drawing": drawing,
            "contact_id": visit.link.contact_id.id, "date": fields.Datetime.now(),
            "ip": visit.ip, "browser": visit.browser, "currency_id": self.currency_id.id,
            "total": self.total,
        })  # fmt: skip
        signature._seal()
        self._confirmed(name)
        text = _for(self._staff_lang(), "Signed the quotation as {name}.", name=name)
        self._tell(f"<p>{escape(text)}</p>", visit)
        contact = visit.link.contact_id
        if contact.email:  # their copy
            self._message_post(
                body_html=f"<p>{escape(_('Thank you for your order. This is what you signed.'))}</p>",
                subject=self._title(), message_type="email", recipient_ids=contact.ids,
                email_from=self._sender(), notify_followers=False,
                attachments=[(signature.document_name, signature.document)],
            )  # fmt: skip
        return _("Thank you for your order.")

    @api.private
    def _sender(self) -> str | None:
        """Emails about an order come from its salesperson."""
        from email.utils import formataddr

        user = self.user_id.sudo()
        return formataddr((user.name or "", user.email)) if user.email else None


def _lines(text: Any) -> str:
    return escape(text or "").replace("\n", "<br>")


def _paragraph(text: Any) -> str:
    return f'<p class="text">{escape(text)}</p>' if text else ""


def _drawing(value: str) -> bytes | bool:
    """The picture of a drawn signature. Anything else than a small PNG is refused."""
    if not value:
        return False
    try:
        data = base64.b64decode(value.removeprefix(PNG), validate=True)
    except (binascii.Error, ValueError):
        data = b""
    info = image_info(data)
    if (
        not value.startswith(PNG) or len(data) > MAX_DRAWING or not info
        or info.mimetype != "image/png" or max(info.width, info.height) > 4000
    ):  # fmt: skip
        raise UserError(_("The signature could not be read. Draw it again, or leave it out."))
    return data
