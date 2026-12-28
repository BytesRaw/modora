# SPDX-License-Identifier: Apache-2.0
"""Staying in touch: cadences of stages, contacts logged by hand, and meetings."""

from __future__ import annotations

from collections import defaultdict
from html import escape
from typing import Any

from modora import _, ui, view
from modora.exceptions import UserError
from modora.orm import Command, api, fields, models
from modora.tools.html import text_to_html

CONTACTS = [("call", "Call"), ("email", "Email"), ("meeting", "Meeting")]
RESULTS = [("reached", "Reached"), ("message", "Left a message"), ("no_answer", "No answer")]
REPLIES = [("needs_action", "No answer yet"), ("accepted", "Accepted"), ("tentative", "Maybe"),
           ("declined", "Declined")]  # fmt: skip


class CrmDealFollowUp(models.Model):
    _inherit = "crm.deal"

    meeting_count = fields.Integer(string="Meetings", compute="_compute_meetings")
    next_meeting = fields.Datetime(compute="_compute_meetings")
    next_meeting_reply = fields.Selection(REPLIES, string="The customer's answer",
                                          compute="_compute_meetings")  # fmt: skip

    def _compute_meetings(self) -> None:
        """The meetings about each deal, whoever may read them, and what the people outside
        answered to the next one."""
        now, events = fields.Datetime.now(), self.env["agenda.event"].sudo()
        about = [("res_model", "=", self._name), ("res_id", "in", self.ids),
                 ("state", "=", "confirmed")]  # fmt: skip
        found = events.search(about, order="start, id") if self.ids else events
        by_deal: dict[int, list[Any]] = defaultdict(list)
        for event in found:
            by_deal[event.res_id].append(event)
        for deal in self:
            meetings = by_deal.get(deal.id, [])
            following = next((event for event in meetings if event.stop >= now), None)
            deal.meeting_count = len(meetings)
            deal.next_meeting = following.start if following else False
            guests = following.attendee_ids.filtered(lambda a: not a.user_id) if following else None
            deal.next_meeting_reply = _reply_of(guests) if guests else False

    @api.private
    def _message_contacts(self) -> dict[int, list[int]]:
        """A deal is about its contact, else about its organization."""
        return {
            deal.id: [who.id] for deal in self if (who := deal.contact_id or deal.organization_id)
        }

    # ------------------------------------------------------------ cadences
    @api.private
    def _log_moves(self, before: dict[int, tuple[int, Any]]) -> None:
        super()._log_moves(before)  # type: ignore[misc]
        stages = self.env["crm.pipeline.stage"].sudo()
        left: dict[Any, list[int]] = defaultdict(list)
        for deal in self:
            if deal.id in before and deal.kind == "open":
                cadence = stages.browse(before[deal.id][0]).cadence_id
                if cadence and cadence != deal.stage_id.sudo().cadence_id:
                    left[cadence].append(deal.id)
        for cadence, ids in left.items():
            self.browse(ids).cadence_stop(cadence.id)
        closed = self.filtered(lambda d: d.kind != "open" and d.id in before)
        if closed:
            closed.cadence_stop()
        for stage, deals in self._by_stage().items():
            cadence = stage.cadence_id
            if stage.kind == "open" and cadence.active and cadence.step_ids:
                deals.cadence_start(cadence.id)

    @api.private
    def _hand_over(self, user_id: int) -> None:
        """What cadences planned while nobody owned the deals is for their owner."""
        planned = self.env["mail.activity"].sudo().search(
            [("res_model", "=", self._name), ("res_id", "in", self.ids),
             ("cadence_step_id.assignee", "=", "field"),
             ("cadence_step_id.assignee_field", "=", "user_id"), ("user_id", "!=", user_id)]
        )  # fmt: skip
        if planned:
            planned.write({"user_id": user_id})

    # ------------------------------------------------------------ contacts
    @api.batch_action("Log a contact", icon="phone", sequence=8)
    @api.readonly
    def action_log(self) -> dict[str, Any]:
        """Note a call, an email or a meeting, and plan what follows."""
        action = self.env["sys.action"].load_action("crm.action_log")
        return {**action, "context": {"active_ids": self.ids}}

    @view(id="deal_form_followup", inherit_id="crm.deal_form")
    def _view_form_followup(self) -> Any:
        return ui.inherit(
            ui.after(ui.button("action_lost"), ui.button("action_log", string="Log a contact",
                                                         invisible="not id")),
            ui.inside(ui.stat_buttons(), ui.stat_button(
                "crm.action_deal_meetings", type="action", string="Meetings", icon="calendar",
                count="meeting_count",
            )),
            ui.before(ui.field("date_stage"),
                      ui.field("next_meeting", invisible="not next_meeting"),
                      ui.field("next_meeting_reply", widget="badge",
                               invisible="not next_meeting_reply")),
        )  # fmt: skip


class CrmDealLog(models.TransientModel):
    _name = "crm.deal.log"
    _description = "Log a contact"

    deal_ids = fields.Many2many("crm.deal", string="Deals")
    kind = fields.Selection(CONTACTS, string="What", required=True, default="call")
    result = fields.Selection(RESULTS, default="reached")
    note = fields.Text(string="What was said")
    next_kind_id = fields.Many2one("mail.activity.kind", string="Then", ondelete="cascade",
                                   help="Plan the next activity.")  # fmt: skip
    next_summary = fields.Char(string="About")
    next_date = fields.Date(string="On")

    def default_get(self, fields_list: Any) -> dict[str, Any]:
        values = super().default_get(fields_list)
        ids = self.env.context.get("active_ids") or []
        if ids and "deal_ids" in list(fields_list):
            values["deal_ids"] = [Command.set(list(ids))]
        return values

    def _compute_display_name(self) -> None:
        for wizard in self:
            wizard.display_name = _("Log a contact")

    @api.onchange("next_kind_id")
    def _onchange_next_kind(self) -> None:
        kind = self.next_kind_id
        if kind:
            self.next_summary = self.next_summary or kind.summary or kind.name
            self.next_date = kind._deadline()

    def action_log(self) -> dict[str, Any]:
        """Note it on the deals; what the user had planned of the kind until today is done."""
        self.ensure_one()
        deals = self.deal_ids
        if not deals:
            raise UserError(_("Choose the deals it was about."))
        deals.check_access("read")
        what = dict(CONTACTS)[self.kind]
        if self.kind == "call" and self.result:
            what = f"{what}: {dict(RESULTS)[self.result]}"
        planned = self.env["mail.activity"].search(
            [("res_model", "=", "crm.deal"), ("res_id", "in", deals.ids),
             ("user_id", "=", self.env.uid), ("kind_id.category", "=", self.kind),
             ("date_deadline", "<=", fields.Date.today(self))]
        )  # fmt: skip
        if planned:
            planned.action_done()
        body = f"<p><strong>{escape(what)}</strong></p>{text_to_html(self.note or '')}"
        deals._message_log_many(dict.fromkeys(deals.ids, body))
        if self.kind != "call" or self.result == "reached":
            deals._answered()
        if self.next_kind_id or self.next_summary:
            deals.activity_schedule(self.next_summary, self.next_date, kind=self.next_kind_id.id)
        return {"type": "close"}

    @view(id="deal_log_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("action_log", string="Log", class_="md-primary")),
            ui.sheet(
                ui.group(ui.field("kind"), ui.field("result", invisible="kind != 'call'"),
                         ui.field("note"),
                         ui.field("deal_ids", widget="many2many_tags",
                                  options={"no_create": True}), name="contact"),
                ui.group(ui.field("next_kind_id", options={"no_create": True}),
                         ui.field("next_summary", invisible="not next_kind_id"),
                         ui.field("next_date", invisible="not next_kind_id"),
                         string="And then", name="next"),
            ),
            string="Log a contact", create=False, delete=False,
        )  # fmt: skip


class AgendaEventDeals(models.Model):
    _inherit = "agenda.event"

    def create(self, vals_list: Any) -> Any:
        """Meeting a customer answers them."""
        events = super().create(vals_list)
        about = {event.res_id for event in events if event.res_model == "crm.deal"}
        deals = self.env["crm.deal"]
        if about and not self.env.su and deals._access_info("read")[0]:
            deals.search([("id", "in", sorted(about))])._answered()
        return events


class AgendaAttendeeDeals(models.Model):
    _inherit = "agenda.attendee"

    @api.private
    def _answer(self, reply: str, comment: str | None = None) -> None:
        """What customers answer to a meeting is on the thread of its deal."""
        super()._answer(reply, comment)  # type: ignore[misc]
        said = {"accepted": _("accepted"), "tentative": _("may come to"),
                "declined": _("declined")}[reply]  # fmt: skip
        bodies: dict[int, str] = {}
        for attendee in self:
            event = attendee.event_id
            if event.res_model == "crm.deal" and not attendee.user_id and (
                event.res_id not in bodies  # a series is answered once
            ):  # fmt: skip
                text = f"{attendee.contact_id.name} {said}: {event.name}, {event._when()}"
                bodies[event.res_id] = text_to_html(f"{text}\n{comment}" if comment else text)
        if bodies:
            deals = self.env["crm.deal"].sudo().browse(list(bodies)).exists()
            deals._message_log_many({deal.id: bodies[deal.id] for deal in deals})


def _reply_of(guests: Any) -> str:
    """The answer that matters of several: who declined, else who did not answer yet…"""
    replies = {guest.reply for guest in guests}
    return next(r for r in ("declined", "needs_action", "tentative", "accepted") if r in replies)
