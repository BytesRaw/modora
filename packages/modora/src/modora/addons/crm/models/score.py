# SPDX-License-Identifier: Apache-2.0
"""How promising a deal is, from 0 to 100, and why.

Two things make a score. **Fit** is what the company knows: rules that give points to the deals
of a domain. The **likelihood** of winning is what closed deals teach: naive Bayes over a few
features, one model per pipeline, learned every night from one grouped count per feature. The
score is the mean of both, or the one there is. Every part of it is a number of points of a
named factor, and the strongest are kept on the deal.
"""

from __future__ import annotations

import math
from collections import defaultdict
from html import escape
from typing import Any, NamedTuple

import sqlalchemy as sa

from modora import _, ui, view
from modora.addons.base.models.sys_access import shared
from modora.orm import SUPERUSER_ID, api, fields, models

from ..domains import check_domains, read_domain

ENOUGH = 30
"""Deals won, and deals lost, that a pipeline needs before it is learned from."""
BATCH = 10_000
"""Deals scored by one job."""
KEPT = 5
"""Factors a deal keeps."""
BOUNDS = (1_000, 3_000, 10_000, 30_000, 100_000, 300_000, 1_000_000)
"""Where the bins of the value begin."""
OWN = ("source_id", "channel_id", "campaign_id", "user_id", "team_id")
"""Features that are links of the deal."""
OF_WHOM = ("country_id", "industry_id")
"""Features of the organization, or of the person when there is none."""
LABEL = "label_ids"


class Learned(NamedTuple):
    """What the closed deals of a pipeline say, as log-odds."""

    prior: float
    weights: dict[str, dict[str, float]]


class Rule(NamedTuple):
    name: str
    points: int
    pipeline_id: int | None
    domain: str


class Scoring(NamedTuple):
    """What deals are scored by, the same for all of them: read once per process and change."""

    rules: list[Rule]
    learned: dict[int, Learned]


def _load_scoring(env: Any) -> Scoring:
    root = env(user=SUPERUSER_ID, su=True, context={})
    rules = root["crm.score_rule"].search([])
    ready = root["crm.score_model"].search([("is_ready", "=", True)])
    return Scoring(
        [Rule(r.name, r.points, r.pipeline_id.id or None, r.domain) for r in rules],
        {m.pipeline_id.id: Learned(m.prior, m.weights or {}) for m in ready},
    )


class CrmScoring(models.AbstractModel):
    """Whoever changes the records has them read again, here and in the other processes."""

    _name = "crm.scoring"
    _description = "What deals are scored by"

    def create(self, vals_list: Any) -> Any:
        records = super().create(vals_list)
        self.env["sys.access"]._access_changed()
        return records

    def write(self, vals: Any) -> bool:
        result = super().write(vals)
        self.env["sys.access"]._access_changed()
        return result

    def unlink(self) -> bool:
        result = super().unlink()
        self.env["sys.access"]._access_changed()
        return result


class CrmScoreRule(models.Model):
    _name = "crm.score_rule"
    _inherit = "crm.scoring"
    _description = "Score rule"
    _order = "sequence, id"

    name = fields.Char(required=True, translate=True, help="What the deal's form says.")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    pipeline_id = fields.Many2one("crm.pipeline", string="Pipeline", ondelete="cascade",
                                  index=True, help="Empty: all.")  # fmt: skip
    domain = fields.Text(required=True, help="The deals that get the points, e.g. "
                         "[('organization_id.country_id.code', '=', 'DE')].")  # fmt: skip
    points = fields.Integer(required=True, default=10, help="Out of 100; less than 0 takes away.")

    _points_range = models.Constraint(
        "points BETWEEN -100 AND 100", "Points are between -100 and 100."
    )

    @api.constrains("domain")
    def _check_domain(self) -> None:
        check_domains(self, "domain")

    def create(self, vals_list: Any) -> Any:
        rules = super().create(vals_list)
        self.env["crm.deal"]._ask_scores()
        return rules

    def write(self, vals: Any) -> bool:
        result = super().write(vals)
        if not {"active", "pipeline_id", "domain", "points", "name"}.isdisjoint(vals):
            self.env["crm.deal"]._ask_scores()
        return result

    def unlink(self) -> bool:
        result = super().unlink()
        self.env["crm.deal"]._ask_scores()
        return result

    @view(id="score_rule_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("sequence", widget="handle"), ui.field("name"),
                       ui.field("pipeline_id"), ui.field("domain"), ui.field("points"),
                       editable="bottom")  # fmt: skip


class CrmScoreModel(models.Model):
    _name = "crm.score_model"
    _inherit = "crm.scoring"
    _description = "What closed deals teach"
    _order = "pipeline_id, id"
    _rec_name = "pipeline_id"

    pipeline_id = fields.Many2one("crm.pipeline", string="Pipeline", required=True, readonly=True,
                                  ondelete="cascade")  # fmt: skip
    date = fields.Datetime(string="Learned on", readonly=True)
    won_count = fields.Integer(string="Won", readonly=True)
    lost_count = fields.Integer(string="Lost", readonly=True)
    prior = fields.Float(readonly=True)
    weights = fields.Json(readonly=True)  # {feature: {value: log-odds}}; empty: not enough
    is_ready = fields.Boolean(string="In use", readonly=True, help="Pipelines are learned from "
                              f"once they have {ENOUGH} deals won and {ENOUGH} lost.")  # fmt: skip
    lessons = fields.Html(string="What matters most", compute="_compute_lessons")

    _pipeline_unique = models.UniqueIndex("pipeline_id")

    def _compute_lessons(self) -> None:
        for model in self:
            found = [
                (feature, value, weight)
                for feature, values in (model.weights or {}).items()
                for value, weight in values.items()
            ]
            found.sort(key=lambda row: -abs(row[2]))
            names = self.env["crm.deal"]._feature_names([row[:2] for row in found[:20]])
            learned = Learned(model.prior, {})
            model.lessons = _listed([
                (names[feature, value], _points(learned, weight))
                for feature, value, weight in found[:20]
            ])  # fmt: skip

    @api.model
    @api.private
    def _cron_learn(self) -> int:
        """Learn from the closed deals of every pipeline, then score the open deals again in
        jobs; returns how many models are in use."""
        found = self.env["crm.deal"]._count_closed()
        now = fields.Datetime.now()
        su = self.sudo()
        existing = {model.pipeline_id.id: model for model in su.search([])}
        rows = []
        for pipeline_id, counts in sorted(found.items()):
            won, lost = counts[None][None]
            ready = min(won, lost) >= ENOUGH
            learned = _learn(counts) if ready else Learned(0.0, {})
            vals = {"date": now, "won_count": won, "lost_count": lost, "is_ready": ready,
                    "prior": learned.prior, "weights": learned.weights}  # fmt: skip
            if pipeline_id in existing:
                existing.pop(pipeline_id).write(vals)
            else:
                rows.append({"pipeline_id": pipeline_id, **vals})
        su.create(rows)
        for model in existing.values():  # no closed deal is left
            model.unlink()
        self.env["crm.deal"].sudo()._score_all()
        return su.search_count([("is_ready", "=", True)])

    @view(id="score_model_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("pipeline_id"), ui.field("date"), ui.field("won_count"),
                       ui.field("lost_count"), ui.field("is_ready"),
                       create=False, delete=False)  # fmt: skip

    @view(id="score_model_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(
            ui.group(ui.group(ui.field("pipeline_id"), ui.field("date"), name="main"),
                     ui.group(ui.field("won_count"), ui.field("lost_count"),
                              ui.field("is_ready"), name="counts")),
            ui.group(ui.field("lessons", nolabel=True), string="What matters most", name="lessons",
                     invisible="not is_ready"),
        ), create=False, edit=False, delete=False)  # fmt: skip


class CrmDealScore(models.Model):
    _inherit = "crm.deal"

    score = fields.Integer(compute="_compute_score", store=True, copy=False,
                           help="How promising it is, from 0 to 100.")  # fmt: skip
    score_fit = fields.Integer(string="Fit", compute="_compute_score", store=True, copy=False,
                               help="The points of the score rules, from 0 to 100.")  # fmt: skip
    likelihood = fields.Float(string="Likelihood (%)", digits=(5, 2), compute="_compute_score",
                              store=True, copy=False,
                              help="Of winning it, by the deals closed so far.")  # fmt: skip
    score_factors = fields.Json(compute="_compute_score", store=True, copy=False)
    score_reasons = fields.Html(string="Why", compute="_compute_score_reasons")

    @api.depends(*OWN, "pipeline_id", "priority", "value", LABEL, "expected_close",
                 "contact_id", "organization_id",
                 *(f"{who}.{name}" for who in ("contact_id", "organization_id")
                   for name in OF_WHOM))  # fmt: skip
    def _compute_score(self) -> None:
        for deal in self.filtered(lambda d: type(d.id) is not int):  # being edited in a form
            origin = self.browse(getattr(deal.id, "origin", None) or ())
            deal.score, deal.score_fit = origin.score, origin.score_fit
            deal.likelihood, deal.score_factors = origin.likelihood, origin.score_factors
        deals = self.filtered(lambda d: type(d.id) is int)
        # Reading these with a search would first write what made the scores change: the deals
        # would be updated twice.
        scoring = shared(self.env, "crm.scoring", lambda: _load_scoring(self.env))
        fits, ruled = deals._fits(scoring.rules)
        learned = scoring.learned
        features = deals._features() if learned else {}
        kept: dict[Any, list[Any]] = {}
        for deal in deals:
            pipeline = deal.pipeline_id.id
            model = learned.get(pipeline)
            rules = fits.get(deal.id, [])
            fit = max(0, min(100, sum(points for _name, points in rules)))
            halves = 2 if model and pipeline in ruled else 1
            factors: list[Any] = [(name, points / halves) for name, points in rules]
            chance = 0.0
            if model:
                found = [
                    (key, model.weights[key[0]][key[1]]) for key in features[deal.id]
                    if key[1] in model.weights.get(key[0], {})
                ]  # fmt: skip
                odds = model.prior + sum(weight for _key, weight in found)
                chance = 100 * _logistic(odds)
                at = Learned(odds, {})
                factors += [(key, _points(at, weight) / halves) for key, weight in found]
                deal.score = round(chance if pipeline not in ruled else (fit + chance) / 2)
            else:
                deal.score = fit
            deal.score_fit, deal.likelihood = fit, round(chance, 2)
            factors = [factor for factor in factors if round(factor[1])]
            kept[deal] = sorted(factors, key=lambda factor: -abs(factor[1]))[:KEPT]
        names = self._feature_names([key for all_ in kept.values() for key, _p in all_
                                     if isinstance(key, tuple)])  # fmt: skip
        for deal, factors in kept.items():
            deal.score_factors = [
                [names[key] if isinstance(key, tuple) else key, round(points)]
                for key, points in factors
            ] or False

    @api.depends("score_factors")
    def _compute_score_reasons(self) -> None:
        for deal in self:
            deal.score_reasons = _listed(deal.score_factors or [])

    @api.private
    def _fits(self, rules: list[Rule]) -> tuple[dict[int, list[tuple[str, int]]], set[int]]:
        """The rules each deal matches as ``(name, points)``, one query per rule; and the
        pipelines that have rules."""
        found: dict[int, list[tuple[str, int]]] = defaultdict(list)
        ruled: set[int] = set()
        pipelines = set(self.mapped("pipeline_id").ids)
        for rule in rules:
            only = {rule.pipeline_id} if rule.pipeline_id else pipelines
            ruled |= only
            deals = self.filtered(lambda d, only=only: d.pipeline_id.id in only)
            domain = read_domain(self.env, rule.domain)
            for deal in deals.with_context(active_test=False).filtered_domain(domain):
                found[deal.id].append((rule.name, rule.points))
        return found, ruled

    @api.private
    def _features(self) -> dict[int, list[tuple[str, str]]]:
        """What the models look at: ``{deal id: [(feature, value)]}`` of the values it has."""
        result = {}
        for deal in self:
            who = deal.organization_id or deal.contact_id
            found = [(name, deal[name].id) for name in OWN]
            found += [(name, who[name].id) for name in OF_WHOM]
            found += [(LABEL, label.id) for label in deal.label_ids]
            found.append(("priority", deal.priority))
            found.append(("party", "company" if deal.organization_id else "person"))
            found.append(("value", _bin(deal.value)))
            result[deal.id] = [(name, str(value)) for name, value in found if value]
        return result

    @api.model
    @api.private
    def _count_closed(self) -> dict[int, dict[Any, dict[Any, tuple[int, int]]]]:
        """``{pipeline id: {feature: {value: (won, lost)}}}`` of all closed deals, one grouped
        count per feature; the totals are under ``None``."""
        self.env.flush_all()
        deal = self._sa_table
        contacts = self.env["contact.contact"]._sa_table
        person, company = contacts.alias("person"), contacts.alias("company")
        whom = deal.outerjoin(company, company.c.id == deal.c.organization_id).outerjoin(
            person, person.c.id == deal.c.contact_id
        )
        labels = self._fields[LABEL]
        links = self.pool.metadata.tables[labels.relation]
        labelled = deal.join(links, links.c[labels.column1] == deal.c.id)
        value = sa.case(
            *((deal.c.value < bound, i) for i, bound in enumerate(BOUNDS, 1)),
            else_=len(BOUNDS) + 1,
        )
        asked: list[tuple[str | None, Any, Any, Any]] = [
            (None, sa.null(), deal, None),
            *((name, deal.c[name], deal, None) for name in (*OWN, "priority")),
            *((name, sa.case((deal.c.organization_id.is_not(None), company.c[name]),
                             else_=person.c[name]), whom, None) for name in OF_WHOM),
            (LABEL, links.c[labels.column2], labelled, None),
            ("party", sa.case((deal.c.organization_id.is_not(None), "company"),
                              else_="person"), deal, None),
            ("value", value, deal, deal.c.value > 0),
        ]  # fmt: skip
        result: dict[int, dict[Any, dict[Any, tuple[int, int]]]] = {}
        for name, expression, source, where in asked:
            grouped = sa.select(
                deal.c.pipeline_id.label("pipeline"), expression.label("feature"),
                sa.case((deal.c.kind == "won", 1), else_=0).label("won"),
            ).select_from(source).where(deal.c.kind.in_(["won", "lost"]))  # fmt: skip
            if where is not None:
                grouped = grouped.where(where)
            rows = grouped.subquery()
            columns = [rows.c.pipeline] if name is None else [rows.c.pipeline, rows.c.feature]
            for row in map(
                tuple,
                self.env.cr.execute(
                    sa.select(*columns, sa.func.sum(rows.c.won), sa.func.count()).group_by(*columns)
                ).all(),
            ):
                pipeline, key = row[0], None if name is None else row[1]
                if name is not None and (key is None or key == ""):
                    continue
                won, total = int(row[-2]), int(row[-1])
                values = result.setdefault(pipeline, {}).setdefault(name, {})
                values[key if key is None else str(key)] = (won, total - won)
        return result

    @api.model
    @api.private
    def _feature_names(self, keys: list[tuple[str, str]]) -> dict[tuple[str, str], str]:
        """How the factors are called, e.g. ``Source: Referral``."""
        by_feature: dict[str, set[str]] = defaultdict(set)
        for feature, value in keys:
            by_feature[feature].add(value)
        titles = {"value": _("Value"), "party": _("Customer"), "priority": _("Priority"),
                  "country_id": _("Country"), "industry_id": _("Industry"),
                  LABEL: _("Label")}  # fmt: skip
        result = {}
        for feature, values in by_feature.items():
            field = self._fields.get(feature)
            title = titles.get(feature) or (field.string if field else feature)
            if feature == "value":
                named = {value: _bin_name(int(value)) for value in values}
            elif feature == "party":
                named = {"company": _("a company"), "person": _("a person")}
            elif feature == "priority":
                named = dict(self.fields_get(["priority"], ["selection"])["priority"]["selection"])
            else:
                model = self._fields.get(feature) or self.env["contact.contact"]._fields[feature]
                records = self.env[model.comodel_name].sudo().browse(sorted(map(int, values)))
                named = {str(record.id): record.display_name for record in records.exists()}
            for value in values:
                result[feature, value] = f"{title}: {named.get(value, value)}"
        return result

    # ------------------------------------------------------------ again
    @api.private
    def _ask_scores(self) -> None:
        """Have all open deals scored again soon, after the rules changed: one job."""
        jobs = self.env["sys.job"].sudo()
        mine = [("model", "=", self._name), ("method", "=", "_score_all"),
                ("state", "=", "pending")]  # fmt: skip
        if not jobs.search_count(mine, limit=1):
            self.browse().sudo().with_delay(priority=15, description="Score deals")._score_all()

    @api.model
    @api.private
    def _score_all(self) -> int:
        """Score the open deals again, in jobs of many; returns how many jobs."""
        ids = self.search([("kind", "=", "open")], order="id").ids
        parts = [ids[i : i + BATCH] for i in range(0, len(ids), BATCH)]
        for part in parts:
            self.browse(part).with_delay(priority=20, description="Score deals")._score_again()
        return len(parts)

    @api.private
    def _score_again(self) -> None:
        deals = self.sudo().exists()
        for name in ("score", "score_fit", "likelihood", "score_factors"):
            deals._mark_to_compute(self._fields[name], set())
        self.env.flush_all()

    @view(id="deal_form_score", inherit_id="crm.deal_form")
    def _view_form_score(self) -> Any:
        return ui.inherit(
            ui.xpath("//group[@name='where']", "after")(ui.group(
                ui.field("score", readonly=True),
                ui.field("likelihood", invisible="not likelihood"),
                ui.field("score_reasons", invisible="not score_reasons"),
                name="score", invisible="not score and not score_reasons",
            )),
        )  # fmt: skip

    @view(id="deal_list_score", inherit_id="crm.deal_list")
    def _view_list_score(self) -> Any:
        return ui.inherit(ui.after(ui.field("probability"), ui.field("score", optional="show")))

    @view(id="deal_search_score", inherit_id="crm.deal_search")
    def _view_search_score(self) -> Any:
        return ui.inherit(ui.xpath("//filter[@name='stale']", "after")(
            ui.filter("promising", "Promising", domain=[("score", ">=", 70)]),
        ))  # fmt: skip


def _learn(counts: dict[Any, dict[Any, tuple[int, int]]]) -> Learned:
    """Naive Bayes with Laplace smoothing: how much each value speaks for winning."""
    won, lost = counts[None][None]
    weights: dict[str, dict[str, float]] = {}
    for feature, values in counts.items():
        if feature is None:
            continue
        if feature == LABEL:  # any number of them: each is there or not
            all_won, all_lost, kinds = won, lost, 2
        else:
            all_won = sum(w for w, _l in values.values())
            all_lost = sum(l_ for _w, l_ in values.values())
            kinds = len(values)
        weights[feature] = {
            value: round(math.log((w + 1) / (all_won + kinds) * (all_lost + kinds) / (l_ + 1)), 4)
            for value, (w, l_) in values.items()
        }
    return Learned(math.log((won + 1) / (lost + 1)), weights)


def _logistic(odds: float) -> float:
    return 1 / (1 + math.exp(-max(-500.0, min(500.0, odds))))


def _points(at: Learned, weight: float) -> float:
    """What a factor adds to a likelihood in points of 100: with it less without it."""
    return 100 * (_logistic(at.prior) - _logistic(at.prior - weight))


def _bin(value: float) -> int:
    """The number of a value's bin, from 1; 0 for no value."""
    if not value or value <= 0:
        return 0
    return next((i for i, bound in enumerate(BOUNDS, 1) if value < bound), len(BOUNDS) + 1)


def _bin_name(number: int) -> str:
    if number <= 1:
        return _("under %s", f"{BOUNDS[0]:,}")
    if number > len(BOUNDS):
        return _("%s and more", f"{BOUNDS[-1]:,}")
    return f"{BOUNDS[number - 2]:,} - {BOUNDS[number - 1]:,}"


def _listed(factors: Any) -> str | bool:
    """Factors as a list: ``+12 Source: Referral``."""
    items = "".join(
        f"<li><strong>{round(points):+d}</strong> {escape(name)}</li>" for name, points in factors
    )
    return f"<ul>{items}</ul>" if items else False
