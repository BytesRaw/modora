# SPDX-License-Identifier: Apache-2.0
"""What was asked, and who decided what.

A request is about a content, of which it keeps a checksum, not about a record: it says nothing
about a document that is another by now. Its steps are decided one after the other, each by one
of the people it asks or somebody who stands in for them, and never by whoever asked or whom
the document belongs to.
"""

from __future__ import annotations

from html import escape
from typing import Any

import sqlalchemy as sa

from modora import _, _for, ui, view
from modora.exceptions import AccessError, UserError
from modora.orm import api, fields, models
from modora.tools.formatting import format_amount, format_field

STATES = [("waiting", "Waiting"), ("approved", "Approved"), ("refused", "Refused"),
          ("withdrawn", "Taken back")]  # fmt: skip
STEPS = [("later", "Later"), ("waiting", "Waiting"), ("approved", "Approved"),
         ("refused", "Refused"), ("withdrawn", "Taken back")]  # fmt: skip


class ApprovalRequest(models.Model):
    _name = "approval.request"
    _description = "Approval request"
    _order = "id desc"
    _rec_name = "record_name"

    res_model = fields.Char(string="Model", required=True, readonly=True)
    res_id = fields.Integer(string="Record id", required=True, readonly=True)
    record_name = fields.Char(string="What", readonly=True)
    kind = fields.Char(readonly=True, help="What kind of document it is.")
    action = fields.Char(private=True, readonly=True)
    checksum = fields.Char(private=True, readonly=True)
    requester_id = fields.Many2one("auth.user", string="Asked by", required=True, readonly=True,
                                   ondelete="restrict", index=True)  # fmt: skip
    owner_ids = fields.Many2many("auth.user", string="Belongs to", readonly=True,
                                 relation="approval_request_owner_rel")  # fmt: skip
    date = fields.Datetime(string="Asked on", required=True, readonly=True,
                           default=fields.Datetime.now)  # fmt: skip
    company_id = fields.Many2one("org.company", string="Company", required=True, readonly=True,
                                 ondelete="cascade")  # fmt: skip
    currency_id = fields.Many2one(related="company_id.currency_id", string="Currency")
    amount = fields.Monetary(readonly=True, help="Without taxes, in the company's currency.")
    content = fields.Html(readonly=True, string="As it was asked")
    state = fields.Selection(STATES, string="Status", default="waiting", required=True,
                             readonly=True, index=True)  # fmt: skip
    date_done = fields.Datetime(string="Decided on", readonly=True)
    step_ids = fields.One2many("approval.step", "request_id", string="Steps", readonly=True)
    waits_for = fields.Char(string="Waits for", compute="_compute_waits_for")
    is_for_me = fields.Boolean(string="Asked of me", compute="_compute_is_for_me",
                               search="_search_is_for_me")  # fmt: skip
    can_decide = fields.Boolean(string="To decide", compute="_compute_can_decide",
                                search="_search_can_decide")  # fmt: skip
    can_take_back = fields.Boolean(compute="_compute_can_take_back")
    can_open = fields.Boolean(compute="_compute_can_open")

    _record_idx = models.Index("res_model", "res_id")

    # ------------------------------------------------------------ who
    @api.private
    def _step(self) -> Any:
        """The steps that wait now, one of each request at most."""
        return self.sudo().mapped("step_ids").filtered(lambda step: step.state == "waiting")

    @api.depends("step_ids.state")
    def _compute_waits_for(self) -> None:
        for request in self:
            request.waits_for = ", ".join(request._step().approver_ids.mapped("name")) or False

    @api.depends("step_ids.approver_ids")
    def _compute_is_for_me(self) -> None:
        people = set(self.env["approval.substitute"]._acts_for(self.env.uid))
        for request in self:
            asked = request.sudo().step_ids.filtered(lambda step: step.state != "later")
            request.is_for_me = not people.isdisjoint(asked.mapped("approver_ids").ids)

    @api.private
    def _search_is_for_me(self, operator: str, value: Any) -> list[Any]:
        people = self.env["approval.substitute"]._acts_for(self.env.uid)
        return self._ids_domain(operator, value, [
            ("state", "!=", "later"), ("approver_ids", "in", people),
        ])  # fmt: skip

    @api.depends("state", "step_ids.state", "owner_ids")
    def _compute_can_decide(self) -> None:
        people = set(self.env["approval.substitute"]._acts_for(self.env.uid))
        for request in self:
            request.can_decide = (
                request.state == "waiting"
                and self.env.uid not in request._excluded().ids
                and not people.isdisjoint(request._step().approver_ids.ids)
            )

    @api.private
    def _search_can_decide(self, operator: str, value: Any) -> list[Any]:
        people = self.env["approval.substitute"]._acts_for(self.env.uid)
        return self._ids_domain(operator, value, [
            ("state", "=", "waiting"), ("approver_ids", "in", people),
            ("request_id.requester_id", "!=", self.env.uid),
            ("request_id.owner_ids", "not in", [self.env.uid]),
        ])  # fmt: skip

    @api.private
    def _ids_domain(self, operator: str, value: Any, steps: list[Any]) -> list[Any]:
        if operator not in ("=", "!="):
            raise ValueError(f"operator {operator!r} is not supported here")
        ids = self.env["approval.step"].sudo().search(steps).mapped("request_id").ids
        return [("id", "in" if bool(value) == (operator == "=") else "not in", ids)]

    @api.private
    def _excluded(self) -> Any:
        """Who decides nothing about this request, whatever a rule says."""
        full = self.sudo()
        return full.requester_id | full.owner_ids

    @api.depends("state", "requester_id")
    def _compute_can_take_back(self) -> None:
        for request in self:
            request.can_take_back = (
                request.state == "waiting" and self.env.user in request._excluded()
            )

    def _compute_can_open(self) -> None:
        for request in self:
            known = request.res_model in self.env
            try:
                request.can_open = known and bool(
                    self.env[request.res_model].search_count([("id", "=", request.res_id)])
                )
            except AccessError:  # nothing of this kind is for them
                request.can_open = False

    @api.private
    def _record(self) -> Any:
        """The document, with all rights; ``None`` when it is gone."""
        if self.res_model not in self.env:
            return None
        return self.sudo().env[self.res_model].browse(self.res_id).exists() or None

    # ------------------------------------------------------------ asking
    @api.private
    def _tell_approvers(self) -> None:
        """Inbox items for who decides the step that waits now, and those who stand in."""
        items, requests = [], self.sudo()
        beside: dict[int, Any] = {}
        for row in self.env["approval.substitute"]._today(
            ("user_id", "in", requests._step().mapped("approver_ids").ids)
        ):
            beside[row.user_id.id] = beside.get(row.user_id.id, row.browse()) | row
        for request in requests:
            asked = request._step().approver_ids
            for user in asked:
                rows = beside.get(user.id)
                asked |= rows.substitute_id if rows else user
            for user in asked.filtered("active"):
                if user in request._excluded():
                    continue
                amount = format_amount(request.amount, request.currency_id, user.lang)
                items.append({
                    "user_id": user.id, "kind": "approval", "author_id": request.requester_id.id,
                    "res_model": self._name, "res_id": request.id,
                    "record_name": request.record_name,
                    "summary": _for(user.lang, "Approve {what} for {amount}?",
                                    what=request.record_name, amount=amount),
                })  # fmt: skip
        self.env["mail.inbox"].sudo()._notify(items)

    @api.private
    def _settle_inbox(self) -> None:
        """Nobody has to look at these requests any more."""
        inbox = self.env["mail.inbox"].sudo()
        items = inbox.search([("res_model", "=", self._name), ("res_id", "in", self.ids),
                              ("is_read", "=", False), ("kind", "=", "approval")])  # fmt: skip
        users = items.mapped("user_id").ids
        items.write({"is_read": True})
        inbox._push_counts(users)

    # ------------------------------------------------------------ deciding
    @api.private
    def _lock(self) -> None:
        """Two people may decide at the same moment: the second sees what the first did."""
        table = self.sudo()._sa_table
        ids = sa.select(table.c.id).where(table.c.id.in_(self.ids))
        self.env.cr.execute(ids.order_by(table.c.id).with_for_update())
        self.sudo().invalidate_recordset()
        self.sudo().mapped("step_ids").invalidate_recordset()

    def action_approve(self) -> bool:
        """Say yes. After the last step, what was asked for is done."""
        self._decide("approved")
        return True

    def action_refuse(self) -> dict[str, Any]:
        """Say no, with a reason."""
        self.ensure_one()
        action = self.env["sys.action"].load_action("approvals.action_refuse")
        return {**action, "context": {"active_id": self.id}}

    def action_refuse_because(self, reason: str) -> bool:
        """Say no for ``reason``."""
        reason = str(reason or "").strip()[:2000]
        if not reason:
            raise UserError(_("Say why not: they have to know what to change."))
        self._decide("refused", reason)
        return True

    @api.private
    def _decide(self, answer: str, reason: str = "") -> None:
        self.check_access("read")
        self._lock()
        for request in self.sorted("id"):
            request._decide_one(answer, reason)

    @api.private
    def _decide_one(self, answer: str, reason: str) -> None:
        full = self.sudo()
        if full.state != "waiting":
            raise UserError(_("{what} is decided already: {state}.", what=full.record_name,
                              state=format_field(full, "state")))  # fmt: skip
        me, record = self.env.uid, full._record()
        excluded = full._excluded() | (record._approval_owners() if record else full._excluded())
        if me in excluded.ids:
            raise AccessError(_("Nobody approves their own request."))
        people = self.env["approval.substitute"]._acts_for(me)
        step = full._step()
        if not set(people) & set(step.approver_ids.ids):
            raise AccessError(_("This is for {names} to decide.", names=full.waits_for or ""))
        if record is None:
            full._close("withdrawn")
            return
        if answer == "approved" and record._approval_checksum() != full.checksum:
            raise UserError(_("{what} changed since it was asked. It has to be taken back and "
                              "asked for again.", what=full.record_name))  # fmt: skip
        while step:  # further steps that ask the same person are decided with it
            mine = [user for user in people if user in step.approver_ids.ids]
            if not mine:
                break
            step.write({"state": answer, "decided_by": me, "date": fields.Datetime.now(),
                        "decided_for": mine[0] if mine[0] != me else False,
                        "reason": reason or False})  # fmt: skip
            later = full.step_ids.filtered(lambda one: one.state == "later")
            if answer == "refused" or not later:
                break
            step = later.sorted(lambda one: (one.sequence, one.id))[:1]
            step.state = "waiting"
        full._settle_inbox()
        who = self.env.user.name
        if answer == "refused":
            full._close("refused")
            record._approval_log(_("Refused by {name}: {reason}", name=who, reason=reason))
            full._tell_requester("refused", reason)
        elif full._step():
            record._approval_log(_("Approved by {name}.", name=who))
            full._tell_approvers()
        else:
            full._close("approved")
            record._approval_log(_("Approved by {name}.", name=who))
            full._tell_requester("approved", full._go_on(record))

    @api.private
    def _close(self, state: str) -> None:
        self.mapped("step_ids").filtered(lambda step: step.state in ("later", "waiting")).write(
            {"state": "withdrawn"}
        )
        self.write({"state": state, "date_done": fields.Datetime.now()})
        self._settle_inbox()

    @api.private
    def _go_on(self, record: Any) -> str:
        """Do what was asked for, as the person who asked; returns why it could not be done."""
        user = self.requester_id
        if self.action not in record._approval_actions or not user.active:
            return ""
        own = record.with_user(user).with_context(lang=user.lang or None)
        try:
            with self.env.cr.savepoint():
                getattr(own.with_company(record.company_id), self.action)()
                own.env.flush_all()
        except UserError as exc:
            self.env.invalidate_all()
            return _for(user.lang, "It could not go on by itself: {why}", why=str(exc))
        return ""

    @api.private
    def _tell_requester(self, answer: str, text: str) -> None:
        user = self.requester_id
        said = {
            "approved": _for(user.lang, "Approved: {what}", what=self.record_name),
            "refused": _for(user.lang, "Refused: {what}", what=self.record_name),
        }
        self.env["mail.inbox"].sudo()._notify([{
            "user_id": user.id, "kind": "mention", "author_id": self.env.uid,
            "summary": said[answer], "body": f"<p>{escape(text)}</p>" if text else False,
            "res_model": self.res_model, "res_id": self.res_id, "record_name": self.record_name,
        }])  # fmt: skip

    def action_take_back(self) -> bool:
        """Ask no more: the document can be changed again."""
        self.check_access("read")
        self._lock()
        for request in self:
            if not request.can_take_back:
                raise UserError(_("Only who asked takes a request back, while it waits."))
            request.sudo()._close("withdrawn")
            record = request._record()
            if record:
                record.with_env(self.env(su=True))._approval_log(_("The request was taken back."))
        return True

    def action_open(self) -> dict[str, Any]:
        """The document itself, for who may see it."""
        self.ensure_one()
        return self.env["sys.action"]._open_record(self.res_model, self.res_id)

    # ------------------------------------------------------------ views
    @view(id="request_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("record_name"), ui.field("kind", optional="show"),
            ui.field("requester_id", widget="many2one_avatar"), ui.field("date"),
            ui.field("amount"), ui.field("waits_for"), ui.field("state", widget="badge"),
            ui.field("can_decide", column_invisible=True),
            ui.button("action_approve", string="Approve", invisible="not can_decide"),
            create=False, delete=False,
        )  # fmt: skip

    @view(id="request_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(
                ui.button("action_approve", string="Approve", class_="md-primary",
                          invisible="not can_decide"),
                ui.button("action_refuse", string="Refuse", invisible="not can_decide"),
                ui.button("action_take_back", string="Take back", invisible="not can_take_back",
                          confirm="Take the request back?"),
                ui.button("action_open", string="Open the document", invisible="not can_open"),
                ui.field("state", widget="statusbar",
                         options={"visible": ["waiting", "approved"]}),
            ),
            ui.sheet(
                ui.field("can_decide", invisible=True), ui.field("can_take_back", invisible=True),
                ui.field("can_open", invisible=True),
                ui.group(
                    ui.group(ui.field("kind"), ui.field("amount"),
                             ui.field("waits_for", invisible="not waits_for"), name="what"),
                    ui.group(ui.field("requester_id", widget="many2one_avatar"),
                             ui.field("date"), name="who"),
                ),
                ui.field("content", nolabel=True, readonly=True),
                ui.group(ui.field("step_ids", ui.list(
                    ui.field("name"), ui.field("approver_ids", widget="many2many_tags"),
                    ui.field("state", widget="badge"), ui.field("decided_by"),
                    ui.field("decided_for", optional="show"), ui.field("date"),
                    ui.field("reason"),
                ), nolabel=True, readonly=True), string="Who decides", name="steps"),
            ),
            create=False, delete=False, edit=False,
        )  # fmt: skip

    @view(id="request_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("record_name"), ui.field("requester_id"), ui.field("date"),
            ui.filter("to_decide", "For me to decide", domain=[("can_decide", "=", True)]),
            ui.separator(),
            ui.filter("waiting", "Waiting", domain=[("state", "=", "waiting")]),
            ui.filter("approved", "Approved", domain=[("state", "=", "approved")]),
            ui.filter("refused", "Refused", domain=[("state", "=", "refused")]),
            ui.group_by("state"), ui.group_by("requester_id"), ui.group_by("kind"),
        )  # fmt: skip


class ApprovalStep(models.Model):
    _name = "approval.step"
    _description = "Step of an approval request"
    _order = "sequence, id"

    request_id = fields.Many2one("approval.request", string="Request", required=True, index=True,
                                 ondelete="cascade")  # fmt: skip
    rule_id = fields.Many2one("approval.rule", string="Rule", ondelete="set null")
    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    approver_ids = fields.Many2many("auth.user", string="Asked of",
                                    relation="approval_step_approver_rel")  # fmt: skip
    state = fields.Selection(STEPS, string="Status", default="later", required=True, index=True)
    decided_by = fields.Many2one("auth.user", string="Decided by", ondelete="restrict")
    decided_for = fields.Many2one("auth.user", string="In place of", ondelete="restrict")
    date = fields.Datetime(string="On")
    reason = fields.Text()


class ApprovalRefuse(models.TransientModel):
    _name = "approval.refuse"
    _description = "Refuse a request"

    request_id = fields.Many2one("approval.request", string="Request", required=True,
                                 ondelete="cascade",
                                 default=lambda self: self.env.context.get("active_id") or False)  # fmt: skip
    reason = fields.Text(string="Why not?", required=True, help="They read it.")

    def _compute_display_name(self) -> None:
        for wizard in self:
            wizard.display_name = _("Refuse {what}", what=wizard.request_id.record_name or "")

    def action_refuse(self) -> dict[str, Any]:
        """Refuse the request."""
        self.ensure_one()
        self.request_id.action_refuse_because(self.reason)
        return {"type": "close"}

    @view(id="refuse_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("action_refuse", string="Refuse", class_="md-primary")),
            ui.sheet(ui.group(ui.field("request_id", invisible=True), ui.field("reason"),
                              name="refuse")),
            string="Refuse", create=False, delete=False,
        )  # fmt: skip
