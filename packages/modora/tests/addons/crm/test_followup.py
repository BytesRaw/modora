# SPDX-License-Identifier: Apache-2.0
# pyright: reportOptionalMemberAccess=false
"""P14.7: cadences of stages, contacts logged by hand, meetings and their answers."""

from __future__ import annotations

from datetime import timedelta

import pytest

from modora.exceptions import UserError
from modora.orm import Command, fields


@pytest.fixture
def customer(env):
    return env["contact.contact"].create({"name": "Ines", "email": "ines@reed.example"})


@pytest.fixture
def cadence(env, stages):
    found = env["mail.cadence"].create({
        "name": "Follow up", "model": "crm.deal", "domain": "[('kind', '=', 'open')]",
        "step_ids": [
            Command.create({"sequence": sequence, "kind_id": env.ref("mail.kind_call").id,
                            "summary": summary, "assignee": "field", "assignee_field": "user_id"})
            for sequence, summary in ((1, "First call"), (2, "Second call"))
        ],
    })  # fmt: skip
    stages.proposal.cadence_id = found
    return found


def planned(env, deals) -> list[tuple[str, str]]:
    env.flush_all()
    found = env["mail.activity"].search([("res_model", "=", "crm.deal"),
                                         ("res_id", "in", deals.ids)])  # fmt: skip
    return sorted((activity.summary, activity.user_id.login) for activity in found)


def make(env, people, count=1, **values):
    return env["crm.deal"].create(
        [{"name": f"Deal {i}", "amount": 10, "user_id": people.own.id, **values}
         for i in range(count)]
    )  # fmt: skip


def test_a_stage_starts_and_stops_its_cadence(env, people, stages, cadence):
    deals = make(env, people, 3)
    assert planned(env, deals) == []
    deals.with_user(people.own).write({"stage_id": stages.proposal.id})
    assert planned(env, deals) == [("First call", "own")] * 3
    env["mail.activity"].search([("res_id", "=", deals[0].id),
                                 ("res_model", "=", "crm.deal")]).action_done()  # fmt: skip
    assert planned(env, deals[0]) == [("Second call", "own")]
    deals[0].stage_id = stages.negotiation
    assert planned(env, deals) == [("First call", "own")] * 2
    stages.negotiation.cadence_id = cadence  # both stages: it goes on
    deals[1].stage_id = stages.negotiation
    assert planned(env, deals[1]) == [("First call", "own")]
    said = env["mail.message"].search([("res_model", "=", "crm.deal"), ("res_id", "=", deals[1].id)])  # fmt: skip
    assert sum("Cadence started" in (m.body or "") for m in said) == 1
    deals[1:]._close("won")
    assert planned(env, deals) == []


def test_starting_for_many_takes_as_many_queries(env, people, stages, cadence):
    counts = []
    for size in (5, 200):
        deals = make(env, people, size)
        env.flush_all()
        start = env.cr.query_count
        deals.write({"stage_id": stages.proposal.id})
        env.flush_all()
        counts.append(env.cr.query_count - start)
        assert len(planned(env, deals)) == size
    assert counts[1] <= counts[0] + 6, counts


def test_what_was_planned_goes_to_the_owner(env, people, stages, cadence):
    deal = make(env, people, user_id=False, team_id=False, stage_id=stages.proposal.id)
    assert planned(env, deal) == [("First call", env.user.login)]
    env["crm.assignment_rule"].create({"name": "All", "team_id": people.team.id})._run()
    assert planned(env, deal) == [("First call", deal.user_id.login)]
    assert deal.user_id in people.own | people.mate


def test_logging_a_call(env, people, customer):
    deal = make(env, people, contact_id=customer.id).with_user(people.own)
    deal.sudo()._put({"date_inquiry": fields.Datetime.now()})
    deal.activity_schedule("Call them", kind="mail.kind_call", date_deadline=fields.Date.today())
    deal.activity_schedule("Call again", kind="mail.kind_call",
                           date_deadline=fields.Date.today() + timedelta(days=9))  # fmt: skip
    action = deal.action_log()
    log = env["crm.deal.log"].with_user(people.own).with_context(**action["context"])
    log.create({"result": "no_answer"}).action_log()
    assert deal.message_fetch()["messages"][0]["body"].count("No answer") == 1
    wizard = log.create({"note": "They like <it>.\nMore on Monday.", "result": "reached",
                         "next_kind_id": env.ref("mail.kind_email").id,
                         "next_summary": "Send the offer"})  # fmt: skip
    assert wizard.action_log() == {"type": "close"}
    env.invalidate_all()
    bodies = " ".join(m["body"] for m in deal.message_fetch()["messages"])
    assert "Call: Reached" in bodies and "They like &lt;it&gt;." in bodies
    assert [s for s, _ in planned(env, deal)] == ["Call again", "Send the offer"]
    assert deal.responded_at
    with pytest.raises(UserError, match="Choose the deals"):
        env["crm.deal.log"].create({}).action_log()


def test_a_call_nobody_took_is_no_answer(env, people):
    deal = make(env, people).with_user(people.own)
    deal.sudo()._put({"date_inquiry": fields.Datetime.now()})
    env["crm.deal.log"].with_user(people.own).create(
        {"deal_ids": [Command.set(deal.ids)], "result": "no_answer"}
    ).action_log()
    env.invalidate_all()
    assert not deal.responded_at


def test_a_meeting_the_customer_accepts_shows_on_the_deal(env, people, customer):
    deal = make(env, people, contact_id=customer.id).with_user(people.own)
    deal.sudo()._put({"date_inquiry": fields.Datetime.now()})
    events = env["agenda.event"].with_user(people.own).with_context(
        default_res_model="crm.deal", default_res_id=deal.id)  # fmt: skip
    values = events.default_get(["attendee_ids", "start", "stop", "tz", "user_id", "res_model",
                                 "res_id"])  # fmt: skip
    event = events.create({**values, "name": "Show the plans"})
    assert customer in event.attendee_ids.mapped("contact_id")
    env.invalidate_all()
    assert deal.meeting_count == 1 and deal.next_meeting == event.start
    assert deal.next_meeting_reply == "needs_action" and deal.responded_at
    guest = event.sudo().attendee_ids.filtered(lambda a: a.contact_id == customer)
    guest._answer("accepted", "Looking forward to it")
    env.invalidate_all()
    assert deal.next_meeting_reply == "accepted"
    # a form being edited knows them too, and a new one has none
    shown = ["meeting_count", "next_meeting", "activity_state"]
    assert deal.onchange({"name": "Edited"}, ["name"], shown)["value"] == {
        "meeting_count": 1, "next_meeting": event.start, "activity_state": None,
    }  # fmt: skip
    deal.activity_schedule("Call", fields.Date.today())
    env.invalidate_all()
    draft = env["crm.deal"].new({"name": "Edited"}, origin=deal)
    assert (draft.meeting_count, draft.activity_summary) == (1, "Call")
    assert env["crm.deal"].new({"name": "New"}).meeting_count == 0
    last = deal.message_fetch()["messages"][0]["body"]
    assert "Ines accepted: Show the plans" in last and "Looking forward to it" in last
    event.sudo().action_cancel()
    env.invalidate_all()
    assert deal.meeting_count == 0 and not deal.next_meeting


def test_counting_meetings_is_one_batch(env, people, customer):
    deals = make(env, people, 40, contact_id=customer.id)
    for deal in deals[:5]:
        deal.activity_schedule("Visit", kind="mail.kind_meeting")
    env.invalidate_all()
    start = env.cr.query_count
    assert sum(deals.mapped("meeting_count")) == 5
    deals.mapped("next_meeting_reply")
    assert env.cr.query_count - start <= 5


def test_the_composer_offers_the_customer(env, people, customer):
    deal = make(env, people, contact_id=customer.id).with_user(people.own)
    offered = [{"contact_id": customer.id, "name": "Ines", "email": "ines@reed.example"}]
    assert deal.message_fetch()["suggested"] == offered
    message = env["mail.message"].browse(deal.message_post("Hello", recipient_ids=[customer.id]))
    assert message.recipient_ids == customer
    deal.message_subscribe([customer.id])
    assert deal.message_fetch()["suggested"] == []
