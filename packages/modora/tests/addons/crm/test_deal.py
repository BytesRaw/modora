# SPDX-License-Identifier: Apache-2.0
"""P14.2 and P14.3: pipelines, deals, who sees them, moves, gates and history."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from modora.exceptions import AccessError, UserError, ValidationError
from modora.orm import Command, fields
from modora.tests import assert_query_count


def names(records) -> list[str]:
    return sorted(records.mapped("name"))


# ---------------------------------------------------------------- P14.2
def test_a_new_deal_starts_in_the_first_stage_and_follows_it(env, stages, pipeline):
    deal = env["crm.deal"].create({"name": "Chairs", "amount": 1000})
    assert deal.pipeline_id == pipeline
    assert (deal.stage_id, deal.kind) == (stages.new, "open")
    assert (deal.probability, deal.forecast_category) == (10, "pipeline")
    assert (deal.value, deal.weighted_value) == (1000, 100)
    assert deal.company_id == env.company
    assert deal.currency_id == env.company.currency_id
    # its form shows the same before it is saved
    defaults = env["crm.deal"].default_get(
        ["stage_id", "pipeline_id", "probability", "currency_id"]
    )
    assert defaults == {"stage_id": stages.new.id, "pipeline_id": pipeline.id, "probability": 10,
                        "currency_id": env.company.currency_id.id}  # fmt: skip

    deal.write({"stage_id": stages.proposal.id})
    assert (deal.probability, deal.weighted_value, deal.forecast_category) == (50, 500, "best")
    deal.write({"probability": 0})  # somebody knows better: no value is another thing than 0
    assert (deal.probability, deal.probability_manual) == (0, True)
    deal.write({"stage_id": stages.negotiation.id})
    assert deal.probability == 0
    deal.write({"probability": False})
    assert (deal.probability, deal.probability_manual) == (75, False)
    # the stage changes: the deals that follow it change with it
    hand = env["crm.deal"].create({"name": "Hand", "stage_id": stages.negotiation.id,
                                   "probability": 60})  # fmt: skip
    stages.negotiation.write({"probability": 80, "forecast_category": "best"})
    assert (deal.probability, hand.probability) == (80, 60)
    assert deal.forecast_category == hand.forecast_category == "best"


def test_the_value_is_the_first_year_in_the_company_currency(env):
    euro = env.company.currency_id
    other = env["locale.currency"].with_context(active_test=False).search(
        [("id", "!=", euro.id)], limit=1
    )  # fmt: skip
    env["locale.currency.rate"].create([
        {"currency_id": euro.id, "date": date(2020, 1, 1), "rate": 1.0},
        {"currency_id": other.id, "date": date(2020, 1, 1), "rate": 2.0},
    ])  # fmt: skip
    deals = env["crm.deal"].create([
        {"name": "Once", "amount": 300},
        {"name": "Monthly", "amount": 100, "recurring_amount": 50},
        {"name": "Yearly", "recurring_amount": 600, "recurring_period": "year"},
        {"name": "Abroad", "amount": 100, "recurring_amount": 10, "currency_id": other.id},
    ])  # fmt: skip
    assert deals.mapped("value") == [300, 700, 600, 110]


def test_who_sees_which_deals(env, people):
    deals = env["crm.deal"]
    for user in (people.own, people.mate, people.all):
        deals.with_user(user).create({"name": f"Of {user.name}"})
    assert deals.with_user(people.own).search([]).team_id == people.team
    assert names(deals.with_user(people.own).search([])) == ["Of Own"]
    assert names(deals.with_user(people.lead).search([])) == ["Of Mate", "Of Own"]
    assert names(deals.with_user(people.all).search([])) == ["Of All", "Of Mate", "Of Own"]
    mine = deals.with_user(people.own).search([])
    with pytest.raises(AccessError):
        mine.unlink()
    with pytest.raises(AccessError):
        deals.with_user(people.mate).browse(mine.id).write({"amount": 1})
    with pytest.raises(AccessError):
        env["crm.pipeline"].with_user(people.all).create({"name": "Mine"})
    with pytest.raises(AccessError):
        mine.change_ids.write({"value": 1})
    # the history follows the deals
    changes = env["crm.deal.stage_change"]
    assert changes.with_user(people.own).search([]).deal_id == mine
    assert len(changes.with_user(people.lead).search([])) == 2
    deals.with_user(people.manager).browse(mine.id).unlink()


def test_companies_keep_their_deals_apart(env, people, pipeline):
    other = env["org.company"].create({"name": "Other", "currency_id": env.company.currency_id.id})
    private = env["crm.pipeline"].create({"name": "Theirs", "company_id": other.id})
    theirs = env["crm.deal"].create({"name": "Theirs", "pipeline_id": private.id})
    ours = env["crm.deal"].create({"name": "Ours"})
    assert theirs.company_id == other
    seen = env["crm.deal"].with_user(people.manager).search([("id", "in", (theirs | ours).ids)])
    assert seen == ours
    visible = env["crm.pipeline"].with_user(people.manager).search([])
    assert pipeline in visible and private not in visible


def test_a_pipeline_has_its_board_in_the_menu(env, people):
    sold = env["crm.pipeline"].create({"name": "Renewals", "sequence": 20})
    assert sold.stage_ids.mapped("name") == ["New", "Qualified", "Proposal", "Negotiation",
                                             "Won", "Lost"]  # fmt: skip
    action = env["sys.action"].load_action(f"pipeline-{sold.id}")
    assert action["domain"] == [["pipeline_id", "=", sold.id]]
    assert action["context"] == {"default_pipeline_id": sold.id, "search_defaults": ["current"]}

    def boards() -> list[str]:
        apps = env["sys.menu"].with_user(people.own).load_menus()
        app = next(menu for menu in apps if menu["name"] == "CRM")
        return [m["name"] for menu in app["children"] if menu["name"] == "Pipelines"
                for m in menu["children"]]  # fmt: skip

    assert boards() == ["Sales", "Renewals"]
    sold.write({"name": "Upsell", "sequence": 5})
    assert boards() == ["Upsell", "Sales"]
    env["crm.deal"].create({"name": "One", "pipeline_id": sold.id})
    with pytest.raises(UserError, match="Upsell has deals"):
        sold.unlink()
    sold.active = False
    assert boards() == ["Sales"]
    empty = env["crm.pipeline"].create({"name": "Mistake"})
    menu, window = empty.menu_id, empty.action_id
    empty.unlink()
    assert not menu.exists() and not window.exists()


def test_the_board_has_a_column_for_each_stage(env, stages, pipeline):
    env["crm.pipeline"].create({"name": "Other"})
    env["crm.deal"].create([
        {"name": "A", "amount": 100}, {"name": "B", "amount": 50, "stage_id": stages.proposal.id},
    ])  # fmt: skip
    deals = env["crm.deal"].with_context(default_pipeline_id=pipeline.id)
    result = deals.read_group_spec(
        [["pipeline_id", "=", pipeline.id]], ["stage_id"],
        ["__count", "value:sum", "weighted_value:sum"], lanes=True,
    )  # fmt: skip
    rows = [(g["stage_id"]["display_name"], g["__count"], g["value:sum"] or 0,
             g["weighted_value:sum"] or 0) for g in result["groups"]]  # fmt: skip
    assert rows == [("New", 1, 100, 10), ("Qualified", 0, 0, 0), ("Proposal", 1, 50, 25),
                    ("Negotiation", 0, 0, 0), ("Won", 0, 0, 0), ("Lost", 0, 0, 0)]  # fmt: skip


def test_creating_deals_takes_as_many_queries_for_one_as_for_many(env, stages):
    def make(count: int) -> None:
        env.invalidate_all()
        env["crm.deal"].create([
            {"name": f"Deal {i}", "amount": i, "stage_id": stages.qualified.id,
             "user_id": env.uid} for i in range(count)
        ])  # fmt: skip
        env.flush_all()

    make(2)
    before = env.cr.query_count
    make(5)
    few = env.cr.query_count - before
    assert few <= 30
    with assert_query_count(env, few, exact=False):
        make(200)


# ---------------------------------------------------------------- P14.3
def test_moving_a_thousand_deals_logs_a_thousand_changes(env, stages):
    deals = env["crm.deal"].create([{"name": f"Deal {i}", "amount": 10} for i in range(1000)])
    env.flush_all()
    counts = []
    for number, stage in ((10, stages.qualified), (1000, stages.proposal)):
        env.invalidate_all()
        before = env.cr.query_count
        deals[:number].write({"stage_id": stage.id})
        env.flush_all()
        counts.append(env.cr.query_count - before)
    assert counts[0] <= 40 and counts[1] <= counts[0] + 2  # pages of parameters, not deals
    changes = env["crm.deal.stage_change"].search([("to_stage_id", "=", stages.proposal.id)])
    assert len(changes) == 1000
    assert sorted(set(changes.mapped("from_stage_id.name"))) == ["New", "Qualified"]
    assert set(changes.mapped("value")) == {10}
    assert set(deals.mapped("weighted_value")) == {5}


def test_the_history_tells_how_long_a_deal_stayed(env, stages):
    deal = env["crm.deal"].create({"name": "Slow", "amount": 100})
    deal.date_stage = fields.Datetime.now() - timedelta(days=3)
    deal.write({"stage_id": stages.qualified.id, "amount": 200})
    deal.write({"stage_id": stages.qualified.id})  # it is there already
    last, first = deal.change_ids.sorted("id", reverse=True)
    assert not first.from_stage_id and first.to_stage_id == stages.new
    assert (last.from_stage_id, last.to_stage_id) == (stages.new, stages.qualified)
    assert last.days == pytest.approx(3, abs=0.01)
    assert (first.value, last.value) == (100, 200)
    with pytest.raises(UserError, match="Deals were in New: archive it instead"):
        stages.new.unlink()
    with pytest.raises(UserError, match="New has deals"):
        env["crm.deal"].create({"name": "Another"})
        stages.new.write({"kind": "won"})


def test_a_gate_says_what_each_deal_needs(env, stages):
    field = env["sys.model.field"].search(
        [("model", "=", "crm.deal"), ("name", "in", ["contact_id", "expected_close"])]
    )
    stages.proposal.write({
        "required_field_ids": [Command.set(field.ids)],
        "condition": "[('value', '>', 0)]", "condition_message": "say what it is worth",
    })  # fmt: skip
    contact = env["contact.contact"].create({"name": "Ann"})
    ready = env["crm.deal"].create({"name": "Ready", "contact_id": contact.id, "amount": 5,
                                    "expected_close": fields.Date.today()})  # fmt: skip
    ready.write({"stage_id": stages.proposal.id})
    bare = env["crm.deal"].create([{"name": "Bare"}, {"name": "Poor", "contact_id": contact.id,
                                                      "expected_close": fields.Date.today()}])  # fmt: skip
    with pytest.raises(ValidationError) as refused:
        bare.write({"stage_id": stages.proposal.id})
    assert str(refused.value).split("\n") == [
        "Not ready for Proposal.",
        "Bare: needs Contact, Expected close; say what it is worth",
        "Poor: say what it is worth",
    ]
    # what is given with the move counts, and making a deal there is entering too
    bare[1].write({"stage_id": stages.proposal.id, "amount": 10})
    with pytest.raises(ValidationError, match="Not ready for Proposal"):
        env["crm.deal"].create({"name": "At once", "stage_id": stages.proposal.id})
    with pytest.raises(ValidationError, match="not a domain of crm"):
        stages.new.condition = "[('nothing', '=', 1)]"


def test_closing_and_reopening(env, stages):
    reason = env.ref("crm.reason_price")
    deals = env["crm.deal"].create([
        {"name": "A", "amount": 100, "probability": 33, "stage_id": stages.negotiation.id},
        {"name": "B", "amount": 50},
    ])  # fmt: skip
    action = deals.action_lost()
    wizard = env["crm.deal.close"].with_context(**action["context"]).create({"reason_id": reason.id,
                                                                             "note": "Too late"})  # fmt: skip
    assert wizard.action_close() == {"type": "close"}
    for deal in deals:
        assert (deal.stage_id, deal.kind, deal.probability) == (stages.lost, "lost", 0)
        assert (deal.close_reason_id, deal.close_note) == (reason, "Too late")
        assert deal.date_closed and not deal.forecast_category and not deal.stale_from
    deals[0].write({"probability": 40})  # closed: there is nothing to guess
    assert deals[0].probability == 0
    deals.action_reopen()
    assert deals.mapped("stage_id.name") == ["Negotiation", "New"]
    assert deals.mapped("probability") == [75, 10]
    assert not any(deals.mapped("date_closed")) and not deals.mapped("close_reason_id")
    deals[0]._close("won")
    assert (deals[0].probability, deals[0].forecast_category) == (100, "closed")
    assert deals[0].weighted_value == 100


def test_another_pipeline_takes_the_deal_to_its_first_stage(env, stages):
    other = env["crm.pipeline"].create({"name": "Other"})
    deal = env["crm.deal"].create({"name": "Mover", "stage_id": stages.proposal.id})
    deal.write({"pipeline_id": other.id})
    assert (deal.stage_id.name, deal.stage_id.pipeline_id) == ("New", other)
    deal.write({"stage_id": stages.qualified.id})
    assert deal.pipeline_id == stages.qualified.pipeline_id


def test_stale_deals_are_found_by_a_column(env, stages):
    deals = env["crm.deal"].create([{"name": "Old"}, {"name": "Fresh"}])
    deals[0].date_stage = fields.Datetime.now() - timedelta(days=8)
    assert deals.mapped("is_stale") == [True, False]
    assert env["crm.deal"].search([("is_stale", "=", True)]) == deals[0]
    assert deals[1] in env["crm.deal"].search([("is_stale", "=", False)])
    stages.new.stale_days = 0
    assert not env["crm.deal"].search([("is_stale", "=", True)])


def test_the_board_of_a_pipeline_leaves_out_what_closed_long_ago(env, stages):
    opened, lately, long_ago = deals = env["crm.deal"].create(
        [{"name": "Open"}, {"name": "Lately"}, {"name": "Long ago"}]
    )
    (lately | long_ago).write({"stage_id": stages.won.id})
    long_ago.date_closed = fields.Datetime.now() - timedelta(days=31)
    assert deals.mapped("is_current") == [True, True, False]
    assert env["crm.deal"].search([("is_current", "=", True)]) & deals == opened | lately
    context = stages.won.pipeline_id.action_id.context
    assert context["search_defaults"] == ["current"]
    # an open deal has no closing date, which is how the search finds it
    [late] = env["crm.deal"].create([{"name": "Given", "date_closed": long_ago.date_closed}])
    opened.date_closed = long_ago.date_closed
    assert not late.date_closed and not opened.date_closed
    assert env["crm.deal"].search([("is_current", "=", True)]) & (deals | late) == (
        opened | lately | late
    )


def test_the_names_of_what_a_deal_links_to_are_one_query(env, stages, people):
    source = env["attribution.source"].create({"name": "Fair"})
    stages.new.with_context(lang="fr_FR").name = "Nouveau"
    deals = env["crm.deal"].create([
        {"name": f"D{i}", "source_id": source.id if i else False, "user_id": people.own}
        for i in range(3)
    ])  # fmt: skip
    links = ("company_id", "currency_id", "pipeline_id", "stage_id", "source_id")
    spec = {name: {"fields": {"display_name": {}}} for name in links}
    french = env(user=people.own, su=False, context={"lang": "fr_FR"})["crm.deal"]
    french.browse(deals.ids).read_spec(spec)  # the access rules are known
    env.flush_all()
    env.transaction.cache.clear()
    with assert_query_count(env, 2):  # the deals, and the names
        rows = french.browse(deals.ids).read_spec(spec)
    for row, deal in zip(rows, french.browse(deals.ids), strict=True):
        for name in links:
            linked = deal[name]
            assert row[name] == (
                {"id": linked.id, "display_name": linked.display_name} if linked else None
            )
    assert rows[0]["stage_id"]["display_name"] == "Nouveau"
    assert rows[0]["source_id"] is None and rows[1]["source_id"]["display_name"] == "Fair"


def test_the_card_tells_what_is_next(env):
    deal = env["crm.deal"].create({"name": "Next", "expected_close": fields.Date.today()})
    deal.activity_schedule("Call back", fields.Date.today() - timedelta(days=1))
    deal.activity_schedule("Send the offer", fields.Date.today() + timedelta(days=1))
    assert (deal.activity_summary, deal.activity_state) == ("Call back", "overdue")
    assert env["crm.deal"].search([("closes_this_month", "=", True)]) == deal


def test_contacts_show_their_deals(env, people):
    company = env["contact.contact"].create({"name": "Acme", "is_company": True})
    ann = env["contact.contact"].create({"name": "Ann", "parent_id": company.id})
    env["crm.deal"].with_user(people.own).create([
        {"name": "A", "organization_id": company.id, "contact_id": ann.id},
        {"name": "B", "organization_id": company.id},
    ])  # fmt: skip
    assert (company.deal_count, ann.deal_count) == (2, 1)
    env.invalidate_all()
    assert company.with_user(people.mate).deal_count == 0


def test_the_board_of_all_pipelines_has_their_stages_in_order(env, stages):
    pipelines = env["crm.pipeline"]
    before = pipelines.search([]).ids
    make = [{"name": name, "stage_ids": [("create", 0, {"name": f"{name} {n}", "sequence": 9 - n})
                                         for n in range(3)]} for name in ("Second", "First", "Gone")]  # fmt: skip
    second, first, gone = pipelines.create(make)
    second.sequence, first.sequence, gone.active = 9002, 9001, False
    lanes = env["crm.deal"]._lanes_stage([])
    assert list(dict.fromkeys(lanes.mapped(lambda s: s.pipeline_id.id))) == [
        *before, first.id, second.id,
    ]  # fmt: skip
    ours = lanes.filtered(lambda s: s.pipeline_id == first and s.name.startswith("First"))
    assert ours.mapped("name") == ["First 2", "First 1", "First 0"]
    assert env["crm.deal"]._lanes_stage([("pipeline_id", "=", first.id)]) == lanes.filtered(
        lambda s: s.pipeline_id == first
    )
