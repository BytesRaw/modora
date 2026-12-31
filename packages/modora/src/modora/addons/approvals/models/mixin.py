# SPDX-License-Identifier: Apache-2.0
"""Documents that ask for approval before they go out.

A document of ``catalog.document.mixin`` inherits ``approval.mixin`` as well, names the actions
that may run by themselves once approved, and passes the gate in them::

    _approval_actions = frozenset({"action_order"})

    def action_order(self):
        ready = self._approved("action_order")   # the others are asked for now
        ready._enter("ordered", …)

What belongs to the content that is approved is locked while a request waits: the document calls
:meth:`ApprovalMixin._check_not_waiting` where it refuses changes.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from html import escape
from typing import Any, ClassVar

from modora import _
from modora.exceptions import UserError
from modora.orm import Command, api, fields, models
from modora.tools import amounts, json

from .rule import Part

STATES = [("waiting", "Waits for approval"), ("approved", "Approved"), ("refused", "Refused")]


class ApprovalMixin(models.AbstractModel):
    _name = "approval.mixin"
    _inherit = "mail.thread"  # says on the document who decided what
    _description = "Document that is approved"

    _approval_actions: ClassVar[frozenset[str]] = frozenset()

    approval_state = fields.Selection(STATES, string="Approval", compute="_compute_approval",
                                      search="_search_approval_state")  # fmt: skip
    approval_note = fields.Char(string="About the approval", compute="_compute_approval")

    # ------------------------------------------------------------ shown on the document
    @api.private
    def _approval_requests(self) -> dict[int, Any]:
        """The last request of each record, by its id."""
        requests = self.env["approval.request"].sudo().search(
            [("res_model", "=", self._name), ("res_id", "in", self.ids)], order="id"
        ) if self.ids else ()  # fmt: skip
        return {request.res_id: request for request in requests}

    def _compute_approval(self) -> None:
        last = self._approval_requests()
        for record in self:
            request = last.get(record.id)
            state = request.state if request and request.state != "withdrawn" else False
            note = False
            if state == "waiting":
                note = _("Waits for {names}", names=request.waits_for or "")
            elif state == "refused":
                step = request.step_ids.filtered(lambda one: one.state == "refused")[:1]
                note = _("Refused by {name}: {reason}", name=step.decided_by.name,
                         reason=step.reason or "")  # fmt: skip
            record.approval_state, record.approval_note = state, note

    @api.private
    def _search_approval_state(self, operator: str, value: Any) -> list[Any]:
        if operator not in ("=", "in") or not value:
            raise ValueError("approval_state is searched with = or in, for a status")
        wanted = [value] if isinstance(value, str) else list(value)
        requests = self.env["approval.request"].sudo()
        found = requests.search([("res_model", "=", self._name), ("state", "in", wanted)])
        last = self.browse(sorted(set(found.mapped("res_id"))))._approval_requests()
        return [("id", "in", [key for key, one in last.items() if one.state in wanted])]

    def action_approval_open(self) -> dict[str, Any]:
        """The request that was asked last about this document."""
        self.ensure_one()
        self.check_access("read")
        request = self._approval_requests().get(self.id)
        if not request:
            raise UserError(_("No approval was asked for."))
        return self.env["sys.action"]._open_record("approval.request", request.id)

    def action_approval_take_back(self) -> bool:
        """Take the request that waits back, to change the document."""
        self.check_access("write")
        for request in self._approval_requests().values():
            if request.state == "waiting":
                request._lock()
                request._close("withdrawn")
        self._approval_log(_("The request was taken back."))
        return True

    # ------------------------------------------------------------ the gate
    @api.private
    def _check_not_waiting(self) -> None:
        """Refuse a change of what somebody is looking at to approve it."""
        for record in self:
            request = record._approval_requests().get(record.id) if record.id else None
            if request and request.state == "waiting":
                raise UserError(
                    _("{record} waits for approval by {names}. Take the request back to change "
                      "it.", record=record.display_name, names=request.waits_for or "")
                )  # fmt: skip

    @api.private
    def _approval_rules(self) -> dict[int, Any]:
        """The rules that fit each of these records, by its id."""
        rules = self.env["approval.rule"].sudo().search([("model", "=", self._name)])
        return rules._fitting(self.sudo())

    @api.private
    def _approved(self, action: str) -> Any:
        """Those of these records that ``action`` may go on with. For the others an approval is
        asked now; ``action`` runs again by itself once it is there."""
        self.check_access("write")
        fits = self._approval_rules()
        if not fits:
            return self
        last = self._approval_requests()
        ready, ask = [], []
        for record in self:
            rules, request = fits.get(record.id), last.get(record.id)
            if rules is None:
                ready.append(record.id)
            elif request and request.state == "waiting":
                record._check_not_waiting()
            elif (
                request and request.state == "approved"
                and set(rules.ids) <= set(request.step_ids.mapped("rule_id").ids)
                and request.checksum == record._approval_checksum()
            ):  # fmt: skip
                ready.append(record.id)
            else:
                ask.append(record.id)
        self.browse(ask)._approval_ask(fits, action)
        return self.browse(ready)

    @api.private
    def _approval_ask(self, fits: dict[int, Any], action: str) -> None:
        if not self:
            return
        records, rows = self.sudo(), []
        parts = records._approval_parts()
        for record in records:
            owners = record._approval_owners()
            nobody = owners | self.env.user.sudo()
            rows.append({
                "res_model": self._name, "res_id": record.id, "action": action,
                "record_name": record._approval_title(), "kind": record._approval_kind(),
                "checksum": record._approval_checksum(), "requester_id": self.env.uid,
                "owner_ids": [Command.set(owners.ids)], "company_id": record.company_id.id,
                "amount": amounts.add([part.amount for part in parts[record.id]]),
                "content": record._approval_html(),
                "step_ids": [Command.create({
                    "rule_id": rule.id, "name": rule.name, "sequence": index,
                    "approver_ids": [Command.set(rule._approvers(record, nobody).ids)],
                    "state": "later" if index else "waiting",
                }) for index, rule in enumerate(fits[record.id])],
            })  # fmt: skip
        requests = self.env["approval.request"].sudo().create(rows)
        requests._tell_approvers()
        self._approval_log({
            request.res_id: _("Approval asked of {names}.", names=request.waits_for or "")
            for request in requests
        })  # fmt: skip

    @api.private
    def _approval_check_made(self) -> None:
        """Documents that somebody brings in as done already do not get around the rules."""
        if self.env.su:
            return
        for record_id, rules in self._approval_rules().items():
            raise UserError(
                _("{record} needs an approval by the rule “{rule}”: bring it in as a draft.",
                  record=self.browse(record_id).display_name, rule=rules[0].name)
            )  # fmt: skip

    @api.private
    def _approval_log(self, text: str | dict[int, str]) -> None:
        texts = text if isinstance(text, dict) else dict.fromkeys(self.ids, text)
        self._message_log_many(
            {record_id: f"<p>{escape(line)}</p>" for record_id, line in texts.items()}
        )
        self.invalidate_recordset(["approval_state", "approval_note"], flush=False)

    def unlink(self) -> bool:
        requests = self.env["approval.request"].sudo().search(
            [("res_model", "=", self._name), ("res_id", "in", self.ids),
             ("state", "=", "waiting")]
        )  # fmt: skip
        result = super().unlink()
        if requests:
            requests._close("withdrawn")
        return result

    # ------------------------------------------------------------ what a document says of itself
    @api.private
    def _approval_owners(self) -> Any:
        """Whose document it is: they do not approve it."""
        users = self.env["auth.user"].sudo()
        return self.sudo().user_id if "user_id" in self._fields else users

    @api.private
    def _approval_team(self) -> Any:
        teams = self.env["org.team"].sudo()
        return self.sudo().team_id if "team_id" in self._fields else teams

    @api.private
    def _approval_kind(self) -> str:
        return self._description or self._name

    @api.private
    def _approval_title(self) -> str:
        """How a request names the document: its number and whom it is with."""
        return ": ".join(part for part in (self.display_name, self.contact_id.display_name) if part)

    @api.private
    def _approval_lines(self) -> Any:
        """The lines the document consists of."""
        return self.line_ids.filtered("counts")

    @api.private
    def _approval_discounts(self, lines: Any) -> Iterable[float]:
        """How much less than usual each of ``lines`` costs, in percent."""
        return [line.discount or 0.0 for line in lines]

    @api.private
    def _approval_parts(self, discounts: bool = False) -> dict[int, list[Part]]:
        """What the rules look at, by record id."""
        found = {}
        for record in self:
            lines = record._approval_lines()
            less = record._approval_discounts(lines) if discounts else [0.0] * len(lines)
            currency = record.company_id.currency_id
            found[record.id] = [
                Part(line.product_id.category_id.id,
                     line.untaxed if rate is None else currency.round((line.untaxed or 0.0) * rate),
                     discount)
                for line, rate, discount in zip(lines, lines._company_rates(), less, strict=True)
            ]  # fmt: skip
        return found

    @api.private
    def _approval_content(self) -> dict[str, Any]:
        """What is approved. Another value of any of it needs another approval."""
        return {
            "contact": self.contact_id.id, "company": self.company_id.id,
            "currency": self.currency_id.id, "total": self.total,
            "lines": [
                [line.product_id.id, line.description or "", line.quantity, line.unit_id.id,
                 line.price, line.discount, sorted(line.tax_ids.ids)]
                for line in self._approval_lines()
            ],
        }  # fmt: skip

    @api.private
    def _approval_checksum(self) -> str:
        content = json.dumps(self.sudo()._approval_content())
        data = content if isinstance(content, bytes) else content.encode()
        return hashlib.sha256(data).hexdigest()

    @api.private
    def _approval_html(self) -> str:
        """The document for who decides, who may not be allowed to open it."""
        money, rows = self._money, []
        for line in self._approval_lines():
            quantity = f"{line.quantity or 0.0:g} {line.unit_id.name or ''}".strip()
            less = f" \u2212{line.discount:g}%" if line.discount else ""
            rows.append(
                f"<tr><td>{escape(line.label or '')}</td><td>{escape(quantity)}</td>"
                f"<td>{escape(money(line.price or 0.0) + less)}</td>"
                f"<td>{escape(money(line.untaxed or 0.0))}</td></tr>"
            )
        head = "".join(
            f"<th>{escape(text)}</th>"
            for text in (_("Description"), _("Quantity"), _("Price"), _("Amount"))
        )
        total = _("{untaxed} without taxes, {total} in all", untaxed=money(self.untaxed),
                  total=money(self.total))  # fmt: skip
        return (
            f"<p><strong>{escape(self.contact_id.display_name or '')}</strong></p>"
            f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table>"
            f"<p>{escape(total)}</p>"
        )
