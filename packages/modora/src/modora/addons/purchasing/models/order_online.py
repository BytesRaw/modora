# SPDX-License-Identifier: Apache-2.0
"""What suppliers do through their private link: answer a request, and confirm an order.

The hooks run with all rights for one order (``mail.link.mixin``), so each of them says itself
what is allowed. The page sends back a checksum of what it asked for: an answer to something
that changed meanwhile is not taken, the supplier sees what is asked now.
"""

from __future__ import annotations

import hashlib
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from html import escape
from typing import Any

from modora import _, _for
from modora.addons.mail.models.link import MAX_TEXT, html_lines, html_paragraph
from modora.exceptions import UserError
from modora.orm import api, models
from modora.tools import json
from modora.tools.formatting import format_field
from modora.tools.html import text_to_html

MAX_PRICE = Decimal(10) ** 12
MAX_DAYS = 3650
ANSWERS = ("asked", "answered")


class PurchasingOrderOnline(models.Model):
    _inherit = "purchasing.order"

    # ------------------------------------------------------------ the page
    @api.private
    def _link_title(self) -> str:
        return self._title()

    @api.private
    def _link_document(self) -> tuple[bytes, str] | None:
        return self._print() if self.state in (*ANSWERS, "ordered") else None

    @api.private
    def _asked_lines(self) -> Any:
        return self._printed().filtered(lambda line: line.kind == "product")

    @api.private
    def _checksum(self) -> str:
        """Of what is asked now, not of what was answered."""
        shown = [self.state == "ordered", self.version, self.currency_id.id, [
            [line.id, line.product_id.id, line.description or "", line.quantity, line.unit_id.id]
            for line in self._asked_lines()
        ]]  # fmt: skip
        content = json.dumps(shown)
        data = content if isinstance(content, bytes) else content.encode()
        return hashlib.sha256(data).hexdigest()[:32]

    @api.private
    def _link_page(self, visit: Any) -> str:
        head = self._link_head()
        if self.state not in (*ANSWERS, "ordered"):
            text = {
                "draft": _("This request is being changed. You will hear from us."),
                "unchosen": _("Thank you for your answer. This time we ordered from somebody "
                              "else."),
            }.get(self.state, _("This request was withdrawn."))  # fmt: skip
            return (
                f'<div class="sheet">{head}<h1>{escape(self.name)}</h1>'
                f"<p>{escape(text)}</p></div>{self._link_ask_form(visit)}"
            )
        ordered = self.state == "ordered"
        labels = {"date": _("Date"), "answer_until": _("Answer by"), "date_ordered": _("Ordered on"),
                  "expected_date": _("Comes on"), "user_id": _("Your contact"),
                  "supplier_reference": _("Your reference")}  # fmt: skip
        facts = ("date_ordered", "expected_date") if ordered else ("date", "answer_until")
        listed = "".join(
            f"<dt>{escape(labels[name])}</dt><dd>{escape(format_field(self, name))}</dd>"
            for name in (*facts, "user_id", "supplier_reference") if self[name]
        )  # fmt: skip
        told = ""
        if self.state == "answered":
            text = _("We have your answer. You can still change it.")
            told = f'<p class="told">{escape(text)}</p>'
        elif ordered and self.receipt_state == "all":
            told = f'<p class="told">{escape(_("Everything is here. Thank you."))}</p>'
        return (
            f'<div class="sheet">{head}<h1>{escape(self._title())}</h1>'
            f'<p class="soft">{escape(self.contact_id.display_name)}</p>{told}'
            f'<dl class="facts">{listed}</dl>{html_paragraph(self.intro)}'
            f"{self._ordered_html() if ordered else ''}"
            f"{html_paragraph(self.terms) if ordered else ''}"
            f'<p><a class="button quiet" href="{escape(visit.document)}">'
            f"{escape(_('Open as PDF'))}</a></p></div>"
            f"{self._confirm_html(visit) if ordered else self._answer_html(visit)}"
            f"{self._link_ask_form(visit)}"
        )

    @api.private
    def _amount_of(self, line: Any) -> str:
        return f"{line.quantity or 0.0:g} {line.unit_id.name or ''}".strip()

    @api.private
    def _ordered_html(self) -> str:
        money, rows = self._money, []
        for line in self._asked_lines().filtered("counts"):
            text = html_lines(line.description)
            name = escape(line.product_id.name or "")
            about = f"<small>{text}</small>" if name and text else text
            price = money(line.price or 0.0) + (
                f" \u2212{line.discount:g}%" if line.discount else ""
            )
            rows.append(
                f'<tr><td>{name}{about}</td><td class="num">{escape(self._amount_of(line))}</td>'
                f'<td class="num wide">{escape(price)}</td>'
                f'<td class="num">{escape(money(line.untaxed))}</td></tr>'
            )
        heads = (("", _("Description")), ("num", _("Quantity")), ("num wide", _("Price")),
                 ("num", _("Amount")))  # fmt: skip
        head = "".join(f'<th class="{kind}">{escape(text)}</th>' for kind, text in heads)
        totals = "".join(
            f'<tr><th>{escape(label)}</th><td class="num">{escape(money(amount))}</td></tr>'
            for label, amount in ((_("Without taxes"), self.untaxed),
                                  (_("Taxes"), self.tax_amount), (_("Total"), self.total))
        )  # fmt: skip
        return (
            f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table>"
            f'<table class="totals">{totals}</table>'
        )

    @api.private
    def _answer_html(self, visit: Any) -> str:
        """What is asked, with a price, days and a remark to fill in for each line."""
        given, rows = visit.values, []

        def value(line: Any, name: str, now: Any) -> str:
            return escape(given.get(f"{name}_{line.id}", now if given == {} else "")[:300])

        for line in self._asked_lines():
            known = line.price_manual or line.no_offer
            price = f"{Decimal(str(line.price or 0)):f}" if known and line.price else ""
            none = given.get(f"none_{line.id}") == "1" if given else line.no_offer
            name, text = escape(line.product_id.name or ""), html_lines(line.description)
            code = f"<small>{escape(line.supplier_code)}</small>" if line.supplier_code else ""
            rows.append(
                f'<fieldset class="answer"><legend>{name or text}</legend>{code}'
                f"{f'<small>{text}</small>' if name and text else ''}"
                f"<p><b>{escape(self._amount_of(line))}</b></p>"
                f"<label>{escape(_('Price of one ({currency})', currency=self.currency_id.name))}"
                f'<input type="number" name="price_{line.id}" min="0" step="any" '
                f'value="{value(line, "price", price)}"></label>'
                f"<label>{escape(_('Days to deliver'))}"
                f'<input type="number" name="days_{line.id}" min="0" max="{MAX_DAYS}" step="1" '
                f'value="{value(line, "days", str(line.days) if known and line.days else "")}"></label>'
                f'<label>{escape(_("Remark"))}<input type="text" name="remark_{line.id}" '
                f'maxlength="300" '
                f'value="{value(line, "remark", line.remark or "")}"></label>'
                f'<label class="tick"><input type="checkbox" name="none_{line.id}" value="1"'
                f"{' checked' if none else ''}><span>{escape(_('We do not have it'))}</span></label>"
                "</fieldset>"
            )
        reference = given.get("reference", self.supplier_reference or "")[:200]
        return (
            f'<div class="sheet"><h2>{escape(_("Your answer"))}</h2>'
            f'<p class="soft">{escape(_("Prices are for one, without taxes."))}</p>'
            f'<form method="post" action="{escape(visit.address)}">'
            '<input type="hidden" name="action" value="answer">'
            f'<input type="hidden" name="shown" value="{self._checksum()}">{"".join(rows)}'
            f'<label for="reference">{escape(_("Number of your offer (optional)"))}</label>'
            f'<input type="text" id="reference" name="reference" maxlength="200" '
            f'value="{escape(reference)}"><p><button>{escape(_("Send the answer"))}</button></p>'
            "</form></div>"
        )

    @api.private
    def _confirm_html(self, visit: Any) -> str:
        if self.receipt_state == "all":
            return ""
        given = visit.values
        day = given.get("day", str(self.expected_date or ""))[:10]
        reference = given.get("reference", self.supplier_reference or "")[:200]
        return (
            f'<div class="sheet"><h2>{escape(_("Confirm the order"))}</h2>'
            f'<form method="post" action="{escape(visit.address)}">'
            '<input type="hidden" name="action" value="confirm">'
            f'<input type="hidden" name="shown" value="{self._checksum()}">'
            f'<label for="day">{escape(_("When will it come?"))}</label>'
            f'<input type="date" id="day" name="day" required value="{escape(day)}">'
            f'<label for="reference">{escape(_("Your order number (optional)"))}</label>'
            f'<input type="text" id="reference" name="reference" maxlength="200" '
            f'value="{escape(reference)}"><p><button>{escape(_("Confirm"))}</button></p></form></div>'
        )

    # ------------------------------------------------------------ what they send
    @api.private
    def _link_action(self, name: str, values: dict[str, str], visit: Any) -> str:
        if name not in ("answer", "confirm"):
            return super()._link_action(name, values, visit)  # type: ignore[misc]
        expected = ANSWERS if name == "answer" else ("ordered",)
        if self.state not in expected or values.get("shown") != self._checksum():
            raise UserError(_("This changed in the meantime. Look at it again."))
        if name == "confirm":
            return self._supplier_confirmed(values, visit)
        if self.approval_state == "waiting":
            raise UserError(_("Your answer is being looked at and cannot be changed now."))
        return self._supplier_answered(values, visit)

    @api.private
    def _supplier_answered(self, values: dict[str, str], visit: Any) -> str:
        lines, rows = self._asked_lines(), []
        for line in lines:
            what = line._short()
            none = values.get(f"none_{line.id}") == "1"
            price = None if none else _number(values.get(f"price_{line.id}", ""), MAX_PRICE, what)
            if price is None and not none:
                raise UserError(_("{what}: write your price, or that you do not have it.",
                                  what=what))  # fmt: skip
            days = _number(values.get(f"days_{line.id}", ""), Decimal(MAX_DAYS), what)
            rows.append({
                "price": float(price or 0), "discount": 0.0, "price_manual": True,
                "price_rule_id": False, "no_offer": none, "days": int(days or 0),
                "remark": " ".join(values.get(f"remark_{line.id}", "").split())[:300] or False,
            })  # fmt: skip
        lines.sudo()._write_each(rows)
        reference = " ".join(values.get("reference", "").split())[:200]
        self._put({"state": "answered", "supplier_reference": reference or False})
        text = _for(self._link_lang(), "Answered the request: {total} without taxes.",
                    total=self._money(self.untaxed))  # fmt: skip
        self._link_tell(f"<p>{escape(text)}</p>", visit)
        return _("Thank you, we have your answer.")

    @api.private
    def _supplier_confirmed(self, values: dict[str, str], visit: Any) -> str:
        try:
            day = date.fromisoformat(values.get("day", ""))
        except ValueError:
            raise UserError(_("Say on which day it will come.")) from None
        if not self.date_ordered <= day <= self.date_ordered + timedelta(days=MAX_DAYS):
            raise UserError(_("Say on which day it will come."))
        reference = " ".join(values.get("reference", "").split())[:200]
        self._put({"expected_date": day, "supplier_reference": reference or False})
        text = _for(self._link_lang(), "Confirmed the order. It comes on {day}.",
                    day=format_field(self, "expected_date"))  # fmt: skip
        self._link_tell(text_to_html(text[:MAX_TEXT]), visit)
        return _("Thank you, we are expecting it.")


def _number(text: str, most: Decimal, what: str) -> Decimal | None:
    """A number somebody typed on the page; ``None``: they left it empty."""
    text = text.strip().replace(",", ".")
    if not text:
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:
        number = Decimal("NaN")
    if not number.is_finite() or not 0 <= number <= most:
        raise UserError(_("{what}: “{text}” is not a number we can use.", what=what,
                          text=text[:40]))  # fmt: skip
    return number
