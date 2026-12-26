# SPDX-License-Identifier: Apache-2.0
# pyright: reportOptionalMemberAccess=false
"""P14.8: points of rules, what closed deals teach, and why a deal has its score."""

from __future__ import annotations

import math
import time

import pytest
import sqlalchemy as sa

from modora.exceptions import ValidationError
from modora.orm import Command
from modora.tests import run_jobs


@pytest.fixture
def sources(env):
    return env["attribution.source"].create([{"name": "Referral X"}, {"name": "Cold list X"}])


def make(env, count=1, **values):
    return env["crm.deal"].create([{"name": f"Deal {i}", **values} for i in range(count)])


def close(env, stage, count, **values):
    """Closed deals, written past the rules of moving."""
    deals = make(env, count, **values)
    deals._put({"stage_id": stage.id, "kind": stage.kind})
    env.flush_all()
    return deals


def test_rules_give_points_and_say_so(env, sources):
    rules = env["crm.score_rule"].create([
        {"name": "Recommended", "points": 40, "domain": f"[('source_id', '=', {sources[0].id})]"},
        {"name": "Large", "points": 80, "domain": "[('value', '>', 1000)]"},
        {"name": "Of a list", "points": -30, "domain": f"[('source_id', '=', {sources[1].id})]"},
    ])  # fmt: skip
    deals = make(env) | make(env, source_id=sources[0].id) | make(env, amount=5000) \
        | make(env, amount=5000, source_id=sources[0].id) | make(env, source_id=sources[1].id)  # fmt: skip
    assert deals.mapped("score") == [0, 40, 80, 100, 0]
    assert deals[3].score_factors == [["Large", 80], ["Recommended", 40]]
    assert "<li><strong>-30</strong> Of a list</li>" in deals[4].score_reasons
    deals[0].amount = 2000  # what a rule looks at changes
    assert deals[0].score == 80 and deals[0].likelihood == 0
    rules[1].points = 10
    run_jobs(env)
    env.invalidate_all()
    assert deals.mapped("score") == [10, 40, 10, 50, 0]
    assert env["crm.deal"].search([("score", ">=", 50)]) == deals[3]
    with pytest.raises(ValidationError, match="not a domain"):
        rules[0].domain = "[('nothing', '=', 1)]"


def test_what_closed_deals_teach(env, stages, sources, pipeline):
    good, bad = sources
    label = env["crm.deal.label"].create({"name": "Urgent X"})
    close(env, stages.won, 30, source_id=good.id, amount=5000, label_ids=[Command.set(label.ids)])
    close(env, stages.won, 10, source_id=bad.id)
    close(env, stages.lost, 10, source_id=good.id)
    close(env, stages.lost, 50, source_id=bad.id, amount=500)
    counts = env["crm.deal"]._count_closed()[pipeline.id]
    assert counts[None][None] == (40, 60)
    assert counts["source_id"] == {str(good.id): (30, 10), str(bad.id): (10, 50)}
    assert counts["value"] == {"3": (30, 0), "1": (0, 50)}
    assert counts["label_ids"] == {str(label.id): (30, 0)}
    assert counts["party"] == {"person": (40, 60)}
    env["crm.score_model"]._cron_learn()
    run_jobs(env)
    env.invalidate_all()
    model = env["crm.score_model"].search([("pipeline_id", "=", pipeline.id)])
    assert model.is_ready and (model.won_count, model.lost_count) == (40, 60)
    # by hand: (30 + 1) / (40 + 2) against (10 + 1) / (60 + 2)
    assert model.weights["source_id"][str(good.id)] == pytest.approx(
        math.log(31 / 42 * 62 / 11), abs=1e-3
    )
    assert "Source: Referral X" in model.lessons
    hot, cold = make(env, source_id=good.id, amount=4000), make(env, source_id=bad.id, amount=400)
    assert hot.likelihood > 90 > 20 > cold.likelihood
    assert hot.score == round(hot.likelihood)  # no rule: the likelihood alone
    assert hot.score_factors[0][0] in ("Source: Referral X", "Value: 3,000 - 10,000")
    assert cold.score_factors[0][1] < 0
    env["crm.score_rule"].create({"name": "All", "points": 20, "domain": "[]"})
    late = make(env, source_id=good.id, amount=4000)
    assert late.score == round((20 + late.likelihood) / 2)
    assert ["All", 10] in late.score_factors


def test_few_closed_deals_teach_nothing(env, stages, pipeline):
    close(env, stages.won, 30)
    close(env, stages.lost, 29)
    env["crm.score_model"]._cron_learn()
    model = env["crm.score_model"].search([("pipeline_id", "=", pipeline.id)])
    assert not model.is_ready and not model.weights
    assert make(env).likelihood == 0


def test_scoring_many_takes_as_many_queries(env, stages, sources):
    close(env, stages.won, 30, source_id=sources[0].id)
    close(env, stages.lost, 30, source_id=sources[1].id)
    env["crm.score_rule"].create({"name": "All", "points": 20, "domain": "[]"})
    env["crm.score_model"]._cron_learn()
    counts = []
    for size in (5, 1500):
        deals = make(env, size, source_id=sources[0].id, amount=2000)
        env.invalidate_all()
        start = env.cr.query_count
        deals._score_again()
        counts.append(env.cr.query_count - start)
    assert counts[1] <= counts[0] + 8, counts


def test_a_deal_in_a_form_keeps_its_score(env):
    env["crm.score_rule"].create({"name": "All", "points": 20, "domain": "[]"})
    deal = make(env)
    copy = env["crm.deal"].new({"name": "Other"}, origin=deal)
    assert copy.score == 20 and "All" in copy.score_reasons


@pytest.mark.slow
def test_learning_from_100_000_deals(env, stages, sources, pipeline):
    model = close(env, stages.won, 1, source_id=sources[0].id, amount=2000)
    table = model._sa_table
    row = dict(env.cr.execute(sa.select(table).where(table.c.id == model.id)).mappings().one())
    del row["id"]
    env.cr.execute(sa.insert(table), [
        {**row, "kind": "won" if i % 3 else "lost", "value": i, "source_id": sources[i % 2].id}
        for i in range(100_000)
    ])  # fmt: skip
    start = time.perf_counter()
    env["crm.score_model"]._cron_learn()
    assert time.perf_counter() - start < 60
    found = env["crm.score_model"].search([("pipeline_id", "=", pipeline.id)])
    assert found.won_count + found.lost_count == 100_001 and found.is_ready


def test_a_move_in_a_pipeline_does_not_score_the_deal_again(env, stages, monkeypatch):
    """P20.7: a score follows the pipeline, not the stage."""
    other = env["crm.pipeline"].create({"name": "Other"})
    deal = make(env, name="Moved")
    env.flush_all()
    scored = []
    deals = type(env["crm.deal"])
    fits = deals._fits
    monkeypatch.setattr(
        deals, "_fits", lambda self, rules: scored.append(self) or fits(self, rules)
    )
    for vals in ({"stage_id": stages.won.id}, {"stage_id": stages.new.id, "pipeline_id": stages.new.pipeline_id.id}):  # fmt: skip
        deal.write(vals)
        env.flush_all()
        assert deal.stage_id.id == vals["stage_id"] and deal.pipeline_id == stages.new.pipeline_id
    assert not scored
    deal.write({"stage_id": other._stage().id})
    env.flush_all()
    assert deal.pipeline_id == other and scored == [deal]
