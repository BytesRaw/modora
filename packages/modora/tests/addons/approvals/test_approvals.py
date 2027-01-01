# SPDX-License-Identifier: Apache-2.0
"""P29.2: who is asked, that nobody approves their own, and that a change is asked for again."""

from __future__ import annotations

from datetime import timedelta

import pytest

from modora.exceptions import AccessError, UserError, ValidationError
from modora.orm import Command, fields


def last(record):
    return record.env["approval.request"].sudo().search(
        [("res_id", "=", record.id)], order="id desc", limit=1
    )  # fmt: skip


def as_user(record, user):
    return record.with_user(user)


def sees(record, user) -> bool:
    return bool(record.env(user=user.id, su=False)[record._name].search([("id", "=", record.id)]))


def test_no_rule_asks_nobody(env, quote):
    order = quote()
    order.action_confirm()
    assert order.state == "confirmed" and not last(order)


def test_an_order_waits_and_goes_on_by_itself(env, quote, rule, people):
    rule(amount_from=1000)
    small, big = quote((env["catalog.product"].search([("name", "=", "Pen")]), 5)), quote()
    (small | big).action_confirm()
    assert (small.state, big.state) == ("confirmed", "draft")
    request = last(big)
    assert (big.approval_state, big.approval_note) == ("waiting", "Waits for Max")
    assert (request.amount, request.requester_id, request.state) == (2000, people.anna, "waiting")
    assert "Desk" in request.content and "$2,000.00" in request.content

    inbox = env(user=people.max.id, su=False)["mail.inbox"].load()
    [item] = inbox["items"]
    assert item["summary"] == f"Approve {big.name}: Alice for $2,000.00?"
    assert item["url"] == f"/web/approvals/{request.id}"
    assert [button["label"] for button in item["buttons"]] == ["Approve", "Refuse"]
    # Max does not sell: the request tells him what he needs, the order stays closed to him
    own = as_user(request, people.max)
    assert own.can_decide and not own.can_open and own.record_name.startswith("S0")
    with pytest.raises(AccessError):
        as_user(big, people.max).read(["name"])

    own.action_approve()
    assert big.state == "confirmed" and request.state == "approved"
    assert big.approval_state == "approved"
    again = env(user=people.max.id, su=False)["mail.inbox"].load()
    assert again["unread"] == 0 and again["items"][0]["buttons"] == []
    told = env(user=people.anna.id, su=False)["mail.inbox"].load()["items"]
    assert told[0]["summary"].startswith("Approved: S0")
    with pytest.raises(UserError, match="decided already"):
        own.action_approve()


def test_nobody_approves_their_own(env, quote, rule, people):
    """Not as an approver, not as the leader, not as a substitute, not through a colleague."""
    both = [Command.set([people.anna.id, people.max.id])]
    rule(user_ids=both)
    order = quote()
    order.action_confirm()
    request = last(order)
    assert request.step_ids.approver_ids == people.max
    env["approval.substitute"].create({
        "user_id": people.max.id, "substitute_id": people.anna.id,
        "date_to": fields.Date.today(order),
    })  # fmt: skip
    mine = as_user(request, people.anna)
    assert not mine.can_decide
    for act in (mine.action_approve, lambda: mine.action_refuse_because("No")):
        with pytest.raises(AccessError, match="their own"):
            act()
    # Ben asks for an order of Anna: neither of them decides it
    other = quote()
    as_user(other, people.ben).action_confirm()
    assert last(other).step_ids.approver_ids == people.max
    with pytest.raises(AccessError, match="their own"):
        as_user(last(other), people.anna).action_approve()
    # the document changes hands while it waits: its new owner does not decide it either
    other.sudo().write({"user_id": people.max.id})
    with pytest.raises(AccessError, match="their own"):
        as_user(last(other), people.max).action_approve()


def test_nobody_is_left(env, quote, rule, people):
    made = rule(user_ids=[Command.set([people.anna.id])])
    order = quote()
    with pytest.raises(UserError, match="nobody else than who asks"):
        order.action_confirm()
    assert order.state == "draft"
    people.max.active = False
    made.user_ids = people.anna | people.max
    with pytest.raises(UserError, match="nobody else than who asks"):
        order.action_confirm()


def test_a_changed_order_is_asked_for_again(env, quote, rule, people):
    rule(amount_from=1000)
    order = quote()
    order.action_confirm()
    with pytest.raises(UserError, match="waits for approval by Max"):
        order.line_ids.write({"quantity": 9})
    with pytest.raises(UserError, match="waits for approval by Max"):
        order.action_confirm()
    first = last(order)
    as_user(first, people.max).action_approve()
    order.action_revise()
    order.action_confirm()
    assert order.state == "confirmed" and last(order) == first, "nothing changed: it holds"
    for change in ({"price": 399}, {"quantity": 6}, {"description": "Oak"}, {"discount": 1}):
        order.action_revise()
        order.line_ids.write(change)
        order.action_confirm()
        assert order.state == "draft" and last(order) != first, change
        first = last(order)
        as_user(first, people.max).action_approve()
        assert order.state == "confirmed"
    order.action_revise()
    order.line_ids.write({"quantity": 1})  # below the limit
    order.action_confirm()
    assert order.state == "confirmed" and last(order) == first


def test_what_changed_behind_the_lock_is_not_approved(env, quote, rule, people):
    rule()
    order = quote()
    order.action_confirm()
    order._open()._write_each([{"total": 1.0}])
    with pytest.raises(UserError, match="changed since it was asked"):
        as_user(last(order), people.max).action_approve()


def test_taken_back_and_refused(env, quote, rule, people):
    rule()
    order = quote()
    order.action_confirm()
    order.action_approval_take_back()
    assert last(order).state == "withdrawn" and not order.approval_state
    order.line_ids.write({"quantity": 2})
    order.action_confirm()
    request = as_user(last(order), people.max)
    with pytest.raises(UserError, match="Say why not"):
        request.action_refuse_because(" ")
    env(user=people.max.id, su=False)["approval.refuse"].with_context(
        active_id=request.id).create({"reason": "Too <much>"}).action_refuse()  # fmt: skip
    assert order.state == "draft" and order.approval_state == "refused"
    assert order.approval_note == "Refused by Max: Too <much>"
    order.line_ids.write({"quantity": 1})
    order.action_confirm()
    assert last(order) != request.sudo() and order.approval_state == "waiting"
    asked = last(order)
    order.sudo().unlink()
    assert asked.state == "withdrawn"


def test_steps_follow_each_other(env, quote, rule, people):
    rule("The leader", who="leader", user_ids=[Command.set([people.nora.id])], sequence=1)
    rule("Over 1,000", amount_from=1000, sequence=2)
    order = quote()
    order.action_confirm()
    request = last(order)
    assert request.waits_for == "Lena"
    assert not sees(request, people.max), "not asked yet"
    with pytest.raises(AccessError):
        as_user(request, people.max).action_approve()
    as_user(request, people.lena).action_approve()
    assert request.waits_for == "Max" and order.state == "draft"
    as_user(request, people.max).action_approve()
    assert order.state == "confirmed"
    assert request.step_ids.mapped("decided_by") == people.lena | people.max
    # the leader's own order goes to the people of the rule
    own = quote(by=people.lena)
    own.action_confirm()
    assert last(own).waits_for == "Nora"


def test_one_person_decides_their_steps_at_once(env, quote, rule, people):
    rule("First", sequence=1)
    rule("Second", sequence=2)
    order = quote()
    order.action_confirm()
    as_user(last(order), people.max).action_approve()
    assert order.state == "confirmed"


def test_substitutes(env, quote, rule, people):
    rule()
    today = fields.Date.today(env["sales.order"])
    away = env(user=people.max.id, su=False)["approval.substitute"]
    row = away.create({"substitute_id": people.nora.id, "date_to": today})
    order = quote()
    order.action_confirm()
    request = as_user(last(order), people.nora)
    assert request.can_decide
    assert env(user=people.nora.id, su=False)["mail.inbox"].load()["items"][0]["buttons"]
    request.action_approve()
    step = last(order).step_ids
    assert (step.decided_by, step.decided_for) == (people.nora, people.max)

    row.sudo().write({"date_from": today - timedelta(3), "date_to": today - timedelta(1)})
    late = quote()
    late.action_confirm()
    assert not sees(last(late), people.nora)
    with pytest.raises(AccessError):
        as_user(last(late), people.nora).action_approve()
    with pytest.raises(AccessError):  # nobody makes themselves the substitute of somebody
        env(user=people.nora.id, su=False)["approval.substitute"].create({
            "user_id": people.max.id, "substitute_id": people.nora.id, "date_to": today,
        })  # fmt: skip
    with pytest.raises(ValidationError, match="somebody else"):
        away.create({"substitute_id": people.max.id, "date_to": today})


def test_categories_teams_and_discounts(env, quote, rule, people, shop):
    made = rule(category_ids=[Command.set([shop.furniture.id])], amount_from=1000)

    def asked(*lines, **values) -> bool:
        order = quote(*lines, **values)
        order.action_confirm()
        return order.state == "draft"

    assert asked((shop.desk, 3)), "a category below the one of the rule"
    assert not asked((shop.desk, 2), (shop.pen, 5000)), "pens do not count"
    made.write({"team_ids": [Command.set([people.team.id])]})
    assert not asked((shop.desk, 3), team_id=False)
    made.write({"team_ids": [Command.clear()], "category_ids": [Command.clear()],
                "amount_from": 0, "discount_from": 10})  # fmt: skip
    assert not asked((shop.desk, 1, {"discount": 9.99}))
    assert asked((shop.desk, 1, {"discount": 10}))
    assert asked((shop.desk, 1, {"price": 350})), "a lower price is a discount too"
    assert asked((shop.pen, 1), (shop.desk, 1, {"discount": 50, "optional": True}))


def test_no_way_around(env, quote, rule, people, shop):
    rule(amount_from=1000)
    given = {"contact_id": shop.customer.id, "state": "confirmed",
             "line_ids": [Command.create({"product_id": shop.desk.id, "quantity": 5})]}  # fmt: skip
    own = env(user=people.anna.id, su=False)
    with pytest.raises(UserError, match="bring it in as a draft"), env.cr.savepoint():
        own["sales.order"].create(given)
    order = quote()
    assert order.action_send() is True and order.state == "draft"
    request = last(order)
    for change in ({"state": "approved"}, {"checksum": "x"}):
        with pytest.raises(AccessError):
            as_user(request, people.max).write(change)
    with pytest.raises(AccessError):
        own["approval.step"].create({"request_id": request.id, "name": "x"})
    with pytest.raises(AccessError):
        own["approval.rule"].search([]).read(["name"])
    as_user(request, people.max).action_approve()
    assert order.state == "draft", "approved: Anna is told, and writes the email"
    assert order.action_send()["target"] == "new"
    order.action_mark_sent()
    assert order.state == "sent"


def test_a_rule_made_later_asks_again(env, quote, rule, people):
    rule("First")
    order = quote()
    order.action_send()
    as_user(last(order), people.max).action_approve()
    rule("Second", user_ids=[Command.set([people.nora.id])])
    order.action_confirm()
    assert last(order).state == "waiting"


def test_the_app_shows_with_the_first_rule(env, rule, people):
    app, user = env.ref("approvals.group_app"), env["auth.user"].browse(people.nora.id)
    assert not user.has_group("approvals.group_app")
    made = rule()
    env.flush_all()
    assert app in env.ref("base.group_user").implied_ids
    made.write({"user_ids": [Command.set([people.nora.id])]})
    log = env["mail.message"].search(
        [("res_model", "=", "approval.rule"), ("res_id", "=", made.id)]
    )
    assert any("Approved by: Nora" in (message.body or "") for message in log)
    with pytest.raises(ValidationError, match="say who approves"):
        made.write({"user_ids": [Command.clear()]})


def test_many_orders_take_as_many_statements_as_few(env, quote, rule):
    rule(amount_from=1000)

    def ran(orders) -> int:
        env.flush_all()
        env.invalidate_all()
        before = env.cr.query_count
        orders.action_confirm()
        env.flush_all()
        return env.cr.query_count - before

    orders = [quote() for _i in range(13)]
    many = orders[0].browse([order.id for order in orders])
    few, more = ran(many[:3]), ran(many[3:])
    assert more == few


def test_an_order_made_as_confirmed_is_not_a_way_around(env, shop, rule, people):
    """Also not when its lines come from a template."""
    rule(amount_from=1000)
    template = env["sales.template"].create({"name": "Office", "line_ids": [
        Command.create({"product_id": shop.desk.id, "quantity": 5})]})  # fmt: skip
    orders = env(user=people.anna.id, su=False)["sales.order"]
    for given in (
        {"line_ids": [Command.create({"product_id": shop.desk.id, "quantity": 5})]},
        {"template_id": template.id},
    ):
        with pytest.raises(UserError, match="approv"):
            orders.create({"contact_id": shop.customer.id, "state": "confirmed", **given})


def test_declining_a_draft_is_not_a_way_around(env, quote, rule, people, shop):
    """A declined quotation may still become an order, but nobody approved this one."""
    rule(amount_from=1000)
    order = quote()
    with pytest.raises(UserError, match="status"), env.cr.savepoint():
        order.action_decline()
    brought = env(user=people.anna.id, su=False)["sales.order"].create({
        "contact_id": shop.customer.id, "state": "declined",
        "line_ids": [Command.create({"product_id": shop.desk.id, "quantity": 5})],
    })  # fmt: skip
    brought.action_confirm()
    assert brought.state == "declined"
    assert last(brought).state == "waiting"
    as_user(last(brought), people.max).action_approve()
    assert brought.state == "confirmed"
