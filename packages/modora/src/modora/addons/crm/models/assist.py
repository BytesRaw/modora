# SPDX-License-Identifier: Apache-2.0
"""What Ora can do with deals: tell where one stands, say what to do next, and leave a draft
for its owner. The facts and the suggestions come from the records; the words are Ora's."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from modora import _
from modora.orm import api, fields, models
from modora.tools.html import html_to_text

MESSAGES = 8
"""Messages of a deal's thread that a brief quotes, the latest ones."""
EXCERPT = 600


class CrmDealAssist(models.Model):
    _inherit = "crm.deal"

    @api.tool()
    @api.readonly
    def brief(self) -> list[dict[str, Any]]:
        """Everything that matters about deals, to summarise them or answer questions: who it is
        with, what it is worth, its stages with dates, the latest messages and what is planned."""
        self.check_access("read")
        su = self.env(su=True)
        result = []
        for deal in self:
            about = [("res_model", "=", self._name), ("res_id", "=", deal.id)]
            messages = su["mail.message"].search(
                [*about, ("message_type", "!=", "notification"), ("deleted_date", "=", False)],
                limit=MESSAGES,
            )
            activities = su["mail.activity"].search(about, order="date_deadline, id")
            result.append({
                "deal": deal.name, "status": deal.kind, "stage": deal.stage_id.name,
                "organization": deal.organization_id.name or None,
                "contact": deal.contact_id.name or None, "email": deal.contact_email or None,
                "phone": deal.contact_phone or None, "owner": deal.user_id.name or None,
                "value": deal.value, "currency": deal.company_currency_id.name or None,
                "recurring": f"{deal.recurring_amount} {deal.recurring_period}"
                if deal.recurring_amount else None,
                "probability": deal.probability, "score": deal.score,
                "score_because": deal.score_factors or [], "expected_close": deal.expected_close or None,
                "labels": deal.label_ids.mapped("name"), "source": deal.source_id.name or None,
                "stale": deal.is_stale, "notes": html_to_text(deal.description or "")[:EXCERPT],
                "closed_because": deal.close_reason_id.name or None,
                "history": [
                    {"entered": change.to_stage_id.name, "on": change.date,
                     "days_in_the_stage_before": change.days}
                    for change in deal.change_ids.sorted("id")
                ],
                "messages": [
                    {"from": m.author_id.name or m.email_from, "on": m.date,
                     "text": html_to_text(m.body or "")[:EXCERPT]}
                    for m in messages
                ],
                "planned": [
                    {"what": a.summary, "on": a.date_deadline, "by": a.user_id.name}
                    for a in activities
                ],
            })  # fmt: skip
        return result

    @api.tool()
    @api.readonly
    def next_steps(self) -> list[dict[str, Any]]:
        """What to do next on deals, with the reason for each: late activities, nothing planned,
        too long in a stage, and what is missing to enter the next stage."""
        self.check_access("read")
        today = fields.Date.today(self)
        result = []
        for deal in self:
            steps: list[str] = []
            if deal.kind != "open":
                result.append({"deal": deal.name, "steps": [_("It is closed: nothing to do.")]})
                continue
            if not deal.user_id:
                steps.append(_("Give it an owner."))
            if deal.activity_state == "overdue":
                steps.append(_("Do “%s”, due on %s.", deal.activity_summary, deal.activity_date))
            elif not deal.activity_state:
                steps.append(_("Plan the next activity: nothing is planned."))
            if deal.is_stale:
                days = (fields.Datetime.now() - deal.date_stage).days
                steps.append(_("Move it or close it: %s days in %s.", days, deal.stage_id.name))
            if not deal.contact_id:
                steps.append(_("Find whom to talk to: it has no contact."))
            if not deal.value:
                steps.append(_("Estimate what it is worth."))
            if not deal.expected_close:
                steps.append(_("Agree on a closing date."))
            elif deal.expected_close < today:
                steps.append(_("Set a new closing date: %s is past.", deal.expected_close))
            following = deal.pipeline_id.sudo().stage_ids.filtered(
                lambda s, deal=deal: s.active and s.kind == "open"
                and s.sequence > deal.stage_id.sequence
            )[:1]  # fmt: skip
            needs = following._lacking(deal).get(deal.id) if following else None
            if needs:
                steps.append(_("To enter %s: %s.", following.name, needs))
            result.append({"deal": deal.name, "stage": deal.stage_id.name, "steps": steps})
        return result

    @api.tool(confirm=True)
    def draft_follow_up(self, subject: str, body: str, days: int = 0) -> bool:
        """Leave the draft of a follow-up email on deals: an activity of the owner, due in
        ``days`` days, with the text to check and send. Nothing is sent."""
        self.check_access("write")
        due = fields.Date.today(self) + timedelta(days=max(days, 0))
        for deal in self:
            deal.activity_schedule(
                summary=_("Send: %s", subject.strip()), note=body.strip(), kind="mail.kind_email",
                date_deadline=due, user_id=deal.user_id.id or self.env.uid,
            )  # fmt: skip
        return True
