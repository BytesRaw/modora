# SPDX-License-Identifier: Apache-2.0
"""Deals: one record from first contact to close.

``write({"stage_id": …})`` is the only way a deal changes stage, whoever moves it. It checks the
gate of the stage, closes or reopens the deal, writes its history and gives it the probability
and the forecast category of the stage, unless somebody set others; for any number of deals with
the same number of statements.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from modora import _, ui, view
from modora.exceptions import UserError
from modora.orm import api, fields, models

from .stage import FORECAST, KINDS, SEEN_BY

PRIORITIES = [("0", "Normal"), ("1", "Interesting"), ("2", "Important"), ("3", "Urgent")]
PERIODS = [("month", "a month"), ("year", "a year")]
FOLLOWED = {"probability": "probability_manual", "forecast_category": "forecast_manual"}
"""What a deal takes from its stage, and the field that says that somebody set it instead."""
OPEN = [("kind", "=", "open")]
CURRENT_DAYS = 30
"""How long a closed deal stays on the board of its pipeline."""


def _is_further(stage: Any, reached: Any) -> bool:
    """Whether a deal that got to ``reached`` goes further by entering ``stage``."""
    if stage.kind == "lost":  # of another pipeline: there it got nowhere
        return bool(reached) and reached.sudo().pipeline_id != stage.pipeline_id
    if not reached or reached.sudo().pipeline_id != stage.pipeline_id:
        return True
    return (stage.sudo() | reached.sudo())._furthest() != reached


def _default_company(model: Any) -> Any:
    return model.env.company.id or False


def _default_user(model: Any) -> Any:
    return model.env.uid


def _default_team(model: Any) -> Any:
    return model._teams_of([model.env.uid]).get(model.env.uid, False)


def _default_pipeline(model: Any) -> Any:
    """The pipeline of the user's team, else the first one."""
    pipelines = model.env["crm.pipeline"].search([])
    team = _default_team(model) if any(p.team_id for p in pipelines.sudo()) else None
    return (pipelines.filtered(lambda p: team and p.team_id.id == team) or pipelines)[:1].id


class CrmDeal(models.Model):
    _name = "crm.deal"
    _inherit = ["mail.thread", "attribution.mixin"]  # noqa: RUF012
    _description = "Deal"
    _order = "priority desc, id desc"
    _search_fields = ("name",)
    _custom_fields = True

    name = fields.Char(string="Deal", required=True, tracking=True)
    active = fields.Boolean(default=True)
    contact_id = fields.Many2one("contact.contact", string="Contact", ondelete="restrict",
                                 index=True, tracking=True, help="The person.")  # fmt: skip
    organization_id = fields.Many2one("contact.contact", string="Organization",
                                      ondelete="restrict", index=True, tracking=True,
                                      domain=[("is_company", "=", True)])  # fmt: skip
    contact_email = fields.Char(related="contact_id.email", string="Email")
    contact_phone = fields.Char(related="contact_id.phone", string="Phone")
    user_id = fields.Many2one("auth.user", string="Owner", default=_default_user, index=True,
                              ondelete="set null", tracking=True)  # fmt: skip
    team_id = fields.Many2one("org.team", string="Team", default=_default_team, index=True,
                              ondelete="set null", tracking=True)  # fmt: skip
    company_id = fields.Many2one("org.company", string="Company", default=_default_company,
                                 required=True, ondelete="restrict")  # fmt: skip

    pipeline_id = fields.Many2one("crm.pipeline", string="Pipeline", required=True,
                                  default=_default_pipeline, ondelete="restrict")  # fmt: skip
    stage_id = fields.Many2one("crm.pipeline.stage", string="Stage", required=True,
                               ondelete="restrict", copy=False, tracking=True,
                               lanes="_lanes_stage")  # fmt: skip
    reached_stage_id = fields.Many2one(
        "crm.pipeline.stage", string="Furthest stage", readonly=True, copy=False,
        ondelete="restrict", help="Of its pipeline: what the funnel counts.",
    )  # fmt: skip
    kind = fields.Selection(KINDS, string="Status", readonly=True, copy=False, index=True)
    date_open = fields.Datetime(string="Opened on", default=fields.Datetime.now, required=True,
                                copy=False,
                                help="Reports count it from this day on.")  # fmt: skip
    date_stage = fields.Datetime(string="In this stage since", readonly=True, copy=False)
    date_closed = fields.Datetime(string="Closed on", readonly=True, copy=False)
    stale_from = fields.Datetime(string="Stale from", compute="_compute_stale_from", store=True,
                                 index=True)  # fmt: skip
    is_stale = fields.Boolean(string="Stale", compute="_compute_is_stale",
                              search="_search_is_stale",
                              help="Longer in its stage than the stage allows.")  # fmt: skip
    change_ids = fields.One2many("crm.deal.stage_change", "deal_id", string="History",
                                 readonly=True)  # fmt: skip

    currency_id = fields.Many2one("locale.currency", string="Currency", ondelete="restrict")
    amount = fields.Monetary(string="One-off value", currency_field="currency_id", tracking=True)
    recurring_amount = fields.Monetary(string="Recurring value", currency_field="currency_id",
                                       tracking=True)  # fmt: skip
    recurring_period = fields.Selection(PERIODS, string="Every", default="month", required=True)
    company_currency_id = fields.Many2one(related="company_id.currency_id",
                                          string="Company currency")  # fmt: skip
    value = fields.Monetary(
        compute="_compute_value", store=True, currency_field="company_currency_id",
        help="What the deal is worth in its first year, in the company's currency.",
    )  # fmt: skip
    probability = fields.Float(string="Probability (%)", digits=(5, 2), copy=False,
                               help="The stage's, until somebody sets another. Empty it to "
                               "follow the stage again.")  # fmt: skip
    probability_manual = fields.Boolean(string="Probability set by hand", readonly=True,
                                        copy=False)  # fmt: skip
    weighted_value = fields.Monetary(
        compute="_compute_weighted_value", store=True, currency_field="company_currency_id",
        help="The value times the probability.",
    )  # fmt: skip
    forecast_category = fields.Selection(FORECAST, string="Forecast", copy=False,
                                         help="The stage's, until somebody sets another.")  # fmt: skip
    forecast_manual = fields.Boolean(string="Forecast set by hand", readonly=True, copy=False)
    expected_close = fields.Date(string="Expected close", index=True, tracking=True)

    closes_this_month = fields.Boolean(compute="_compute_closes_this_month",
                                       search="_search_closes_this_month")  # fmt: skip
    is_current = fields.Boolean(compute="_compute_is_current", search="_search_is_current",
                                help="Open, or closed in the last 30 days.")  # fmt: skip

    priority = fields.Selection(PRIORITIES, default="0", required=True)
    label_ids = fields.Many2many("crm.deal.label", string="Labels")
    description = fields.Html(string="Notes")
    close_reason_id = fields.Many2one("crm.close_reason", string="Reason", ondelete="restrict",
                                      index=True, copy=False, tracking=True)  # fmt: skip
    close_note = fields.Text(string="Why", copy=False)

    # a column of the board: its cards in order, a page at a time
    _board_idx = models.Index("stage_id", "priority", "id")
    # Of the thousands of deals of a closed stage, the few its column on the board shows
    _current_idx = models.Index("stage_id", "date_closed")
    # The board's sums and the reports count many deals: what they and the access rules look at
    # is in these indexes, so that they do not read the deals.
    _totals_idx = models.Index("pipeline_id", "stage_id", *SEEN_BY, "value", "weighted_value",
                               where="active IS TRUE")  # fmt: skip
    _opened_idx = models.Index("date_open", *SEEN_BY, "pipeline_id", "reached_stage_id", "kind",
                               "value", where="active IS TRUE")  # fmt: skip
    _closed_idx = models.Index("date_closed", *SEEN_BY, "kind", "source_id", "value",
                               where="active IS TRUE")  # fmt: skip
    _probability_range = models.Constraint(
        "probability >= 0 AND probability <= 100", "A probability is between 0 and 100."
    )

    # ------------------------------------------------------------ computes
    @api.depends("amount", "recurring_amount", "recurring_period", "currency_id",
                 "company_id.currency_id")  # fmt: skip
    def _compute_value(self) -> None:
        """In the company's currency at today's rate (one query per company)."""
        today = fields.Date.today(self)
        by_company: dict[Any, list[Any]] = defaultdict(list)
        for deal in self:
            by_company[deal.company_id].append(deal)
        for company, deals in by_company.items():
            target = company.currency_id
            parts = {deal: deal._amounts() for deal in deals}
            foreign = {currency.id for found in parts.values() for _amount, currency in found
                       if currency} - {target.id}  # fmt: skip
            rates: dict[int, float] = {}
            if foreign and target:
                currencies = target.browse([target.id, *sorted(foreign)])
                rates = currencies._rates(company, today)
            for deal in deals:
                value = 0.0
                for amount, currency in parts[deal]:
                    if currency.id in foreign:
                        amount = amount / rates.get(currency.id, 1.0) * rates.get(target.id, 1.0)
                    value += amount
                deal.value = value

    @api.private
    def _amounts(self) -> list[tuple[float, Any]]:
        """What the deal's value is the sum of, as ``(amount, currency)``. Modules that know
        better what a deal is worth, by its orders, change the first."""
        times = 12 if self.recurring_period == "month" else 1
        return [(self.amount or 0.0, self.currency_id),
                (times * (self.recurring_amount or 0.0), self.currency_id)]  # fmt: skip

    @api.depends("value", "probability")
    def _compute_weighted_value(self) -> None:
        for deal in self:
            deal.weighted_value = (deal.value or 0.0) * (deal.probability or 0.0) / 100

    @api.depends("date_stage", "stage_id.stale_days", "kind")
    def _compute_stale_from(self) -> None:
        for deal in self:
            days = deal.stage_id.stale_days
            deal.stale_from = (
                deal.date_stage + timedelta(days=days)
                if days and deal.date_stage and deal.kind == "open" else False
            )  # fmt: skip

    @api.depends("stale_from")
    def _compute_is_stale(self) -> None:
        now = fields.Datetime.now()
        for deal in self:
            deal.is_stale = bool(deal.stale_from and deal.stale_from <= now)

    def _search_is_stale(self, operator: str, value: Any) -> list[Any]:
        if operator not in ("=", "!="):
            raise ValueError(f"is_stale: operator {operator!r} is not supported")
        now = fields.Datetime.now()
        if bool(value) == (operator == "="):
            return [("stale_from", "<=", now)]
        return ["|", ("stale_from", "=", False), ("stale_from", ">", now)]

    @api.depends("expected_close", "kind")
    def _compute_closes_this_month(self) -> None:
        first, following = _month(fields.Date.today(self))
        for deal in self:
            day = deal.expected_close
            deal.closes_this_month = bool(
                deal.kind == "open" and day and first <= day < following
            )  # fmt: skip

    def _search_closes_this_month(self, operator: str, value: Any) -> list[Any]:
        if operator != "=" or not value:
            raise ValueError("closes_this_month: only = True is supported")
        first, following = _month(fields.Date.today(self))
        return [("kind", "=", "open"), ("expected_close", ">=", first),
                ("expected_close", "<", following)]  # fmt: skip

    @api.depends("kind", "date_closed")
    def _compute_is_current(self) -> None:
        since = fields.Datetime.now() - timedelta(days=CURRENT_DAYS)
        for deal in self:
            deal.is_current = deal.kind == "open" or bool(
                deal.date_closed and deal.date_closed >= since
            )

    def _search_is_current(self, operator: str, value: Any) -> list[Any]:
        if operator != "=" or not value:
            raise ValueError("is_current: only = True is supported")
        since = fields.Datetime.now() - timedelta(days=CURRENT_DAYS)
        # open deals have no closing date: one column, and so one index, says it all
        return ["|", ("date_closed", "=", False), ("date_closed", ">=", since)]

    @api.model
    @api.private
    def _lanes_stage(self, domain: Any) -> Any:
        """The stages of the pipeline a board shows, else of all of them."""
        stages = self.env["crm.pipeline.stage"]
        pipelines = [
            leaf[2] for leaf in domain
            if isinstance(leaf, list | tuple) and leaf[0] == "pipeline_id" and leaf[1] == "="
        ]  # fmt: skip
        if pipelines:
            return stages.search([("pipeline_id", "in", pipelines)])
        # stages come in the order of their pipelines
        return stages.search([("pipeline_id.active", "=", True)])

    # ------------------------------------------------------------ defaults
    @api.model
    @api.private
    def _teams_of(self, user_ids: Any) -> dict[int, int]:
        """``{user id: team id}``: the first team each user is in, else the first they lead."""
        users = list(user_ids)
        if not users:
            return {}
        teams = self.env["org.team"].sudo().search(
            ["|", ("member_ids.user_id", "in", users), ("leader_id", "in", users)]
        )  # fmt: skip
        result: dict[int, int] = {}
        for team in teams:
            for member in team.member_ids:
                result.setdefault(member.user_id.id, team.id)
        for team in teams:
            result.setdefault(team.leader_id.id, team.id)
        return {user: result[user] for user in users if user in result}

    def default_get(self, fields_list: Any) -> dict[str, Any]:
        """A form of a new deal shows the stage it starts in and what comes with it."""
        names = list(fields_list)
        values = super().default_get(names)
        needed = {"stage_id", "currency_id", "probability", "forecast_category"} - values.keys()
        if needed.isdisjoint(names) or not values.get("pipeline_id"):
            return values
        row = self._completed([dict(values)])[0]
        return {**values, **{name: row[name] for name in needed if name in names and name in row}}

    @api.model
    @api.private
    def _completed(self, vals_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The values of new deals with their stage, and what follows from it and the owner."""
        missing = [n for n in ("pipeline_id", "company_id", "user_id", "team_id", "stage_id")
                   if any(n not in vals for vals in vals_list)]  # fmt: skip
        defaults = super().default_get(missing)
        if not any(vals.get("stage_id") for vals in vals_list) and defaults.get("stage_id"):
            defaults.setdefault("pipeline_id", False)
        stages = self.env["crm.pipeline.stage"].sudo().browse(
            {vals.get("stage_id") or defaults.get("stage_id") for vals in vals_list} - {None, False}
        )  # fmt: skip
        by_stage = {stage.id: stage for stage in stages}
        others = {vals["user_id"] for vals in vals_list
                  if vals.get("user_id") and "team_id" not in vals}  # fmt: skip
        teams = self._teams_of(others)
        pipelines: dict[int, Any] = {}
        rows = []
        for given in vals_list:
            vals = {**{n: defaults[n] for n in ("company_id", "user_id") if n in defaults}, **given}
            stage = by_stage.get(vals.get("stage_id") or defaults.get("stage_id"))
            pipeline_id = vals.get("pipeline_id") or defaults.get("pipeline_id")
            if stage is None or (
                "stage_id" not in given and pipeline_id and stage.pipeline_id.id != pipeline_id
            ):
                if not pipeline_id:
                    raise UserError(_("Make a pipeline first (CRM > Configuration > Pipelines)."))
                if pipeline_id not in pipelines:
                    pipeline = self.env["crm.pipeline"].sudo().browse(pipeline_id)
                    pipelines[pipeline_id] = pipeline._stage()
                stage = pipelines[pipeline_id]
                if not stage:
                    raise UserError(_("The pipeline has no open stage."))
            pipeline = stage.pipeline_id
            company = pipeline.company_id
            if company and "company_id" not in given:
                vals["company_id"] = company.id
            if "team_id" not in given:
                own = teams.get(given["user_id"]) if given.get("user_id") else None
                default = defaults.get("team_id") if "user_id" not in given else None
                vals["team_id"] = pipeline.team_id.id or own or default or False
            if not vals.get("currency_id"):
                company = company.browse(vals["company_id"])
                vals["currency_id"] = pipeline.currency_id.id or company.currency_id.id or False
            now = fields.Datetime.now()
            vals.update(stage_id=stage.id, pipeline_id=pipeline.id, kind=stage.kind,
                        date_stage=vals.get("date_stage") or now)  # fmt: skip
            for name, flag in FOLLOWED.items():
                manual = (
                    stage.kind == "open" and not _emptied(vals.get(name))
                    and vals[name] != stage[name]
                )  # fmt: skip
                vals[flag] = manual
                if not manual:
                    vals[name] = stage[name]
            vals["date_closed"] = False if stage.kind == "open" else vals.get("date_closed") or now
            # a deal imported with its history got as far as that says
            told = [value["to_stage_id"] for _code, _id, value in vals.get("change_ids") or ()
                    if isinstance(value, dict) and value.get("to_stage_id")]  # fmt: skip
            been = stage | stage.browse(told).filtered(lambda s, p=pipeline: s.pipeline_id == p)
            vals["reached_stage_id"] = been._furthest().id
            rows.append(vals)
        return rows

    # ------------------------------------------------------------ create and move
    def create(self, vals_list: Any) -> Any:
        deals = super().create(self._completed(vals_list))
        if self._gated():
            for stage, entered in deals._by_stage().items():
                stage._check_gate(entered)
        # deals imported with their history have it already
        told = [bool(vals.get("change_ids")) for vals in vals_list]
        deals.browse(
            [id_ for id_, known in zip(deals.ids, told, strict=True) if not known]
        )._log_moves({})  # fmt: skip
        return deals

    def write(self, vals: Any) -> bool:
        vals = dict(vals)
        stage = self._target_stage(vals)
        moved, before = self.browse(), {}
        if stage:
            moved = self.filtered(lambda d: d.stage_id != stage)
            before = {deal.id: (deal.stage_id.id, deal.date_stage) for deal in moved}
        if moved:
            vals.update(stage_id=stage.id, pipeline_id=stage.pipeline_id.id)
            if all(deal.pipeline_id == stage.pipeline_id for deal in moved):
                del vals["pipeline_id"]  # written, it would have the deals scored again
        elif stage:
            vals.pop("stage_id", None)
            vals.pop("pipeline_id", None)
        touched = [name for name in FOLLOWED if name in vals]
        for name in touched:
            vals[FOLLOWED[name]] = not _emptied(vals[name])
            if _emptied(vals[name]):
                vals.pop(name)
        result = super().write(vals) if vals else True
        if moved:
            moved._enter(stage, vals)
        if vals.get("date_closed"):
            still_open = self.filtered(lambda deal: deal.kind == "open")
            if still_open:
                still_open._put({"date_closed": False})
        if moved or touched:
            (self if touched else moved)._follow_stage()
        if moved:
            if self._gated():
                stage._check_gate(moved)
            moved._log_moves(before)
        return result

    @api.private
    def _gated(self) -> bool:
        """Whether the gates of the stages hold. Only code of the server lets deals pass, with
        ``crm_gate=False`` in the context as superuser: a client sends a context too."""
        return not self.env.su or bool(self.env.context.get("crm_gate", True))

    @api.private
    def _put(self, vals: dict[str, Any]) -> None:
        """Write values that follow from a stage: nothing follows from them."""
        super().write(vals)

    @api.private
    def _target_stage(self, vals: dict[str, Any]) -> Any:
        """The stage ``vals`` ask for, or an empty recordset: the one given, or the first of
        another pipeline."""
        stages = self.env["crm.pipeline.stage"].sudo()
        if vals.get("stage_id"):
            return stages.browse(vals["stage_id"])
        pipeline = vals.get("pipeline_id")
        if pipeline and any(deal.pipeline_id.id != pipeline for deal in self):
            stage = self.env["crm.pipeline"].browse(pipeline)._stage()
            if not stage:
                raise UserError(_("The pipeline has no open stage."))
            return stage
        return stages.browse()

    @api.private
    def _enter(self, stage: Any, given: dict[str, Any]) -> None:
        """What the deals that entered ``stage`` are from now on."""
        now = fields.Datetime.now()
        values: dict[str, Any] = {"kind": stage.kind, "date_stage": now}
        if stage.kind == "open":
            reopened = self.filtered("date_closed")
            if reopened:
                reopened._put({"date_closed": False, "close_reason_id": False, "close_note": False})
        else:
            values |= dict.fromkeys(FOLLOWED.values(), False)
            values["date_closed"] = given.get("date_closed") or now
        ahead = self.filtered(lambda d: _is_further(stage, d.reached_stage_id))
        for deals, reached in ((ahead, stage._furthest()), (self - ahead, None)):
            if deals:
                more = {} if reached is None else {"reached_stage_id": reached.id or False}
                deals._put({**values, **more})

    @api.private
    def _follow_stage(self) -> None:
        """Give deals the probability and the forecast of their stage where nobody set others
        (closed deals always have the stage's)."""
        groups: dict[tuple[Any, ...], list[int]] = defaultdict(list)
        for deal in self:
            follow = tuple(
                name for name, flag in FOLLOWED.items() if deal.kind != "open" or not deal[flag]
            )
            if follow:
                groups[deal.stage_id, follow].append(deal.id)
        for (stage, names), ids in groups.items():
            values = {name: stage.sudo()[name] for name in names}
            values |= {FOLLOWED[name]: False for name in names}
            self.browse(ids)._put(values)

    @api.model
    @api.private
    def _stage_defaults_changed(self, stages: Any, names: set[str]) -> None:
        """The deals of ``stages`` that follow them get their new probability or forecast."""
        for name in names:
            deals = self.search([("stage_id", "in", stages.ids), (FOLLOWED[name], "=", False)])
            for stage, inside in deals._by_stage().items():
                inside._put({name: stage[name]})

    @api.private
    def _by_stage(self) -> dict[Any, Any]:
        groups: dict[Any, list[int]] = defaultdict(list)
        for deal in self:
            groups[deal.stage_id].append(deal.id)
        return {stage.sudo(): self.browse(ids) for stage, ids in groups.items()}

    @api.private
    def _log_moves(self, before: dict[int, tuple[int, Any]]) -> None:
        """One row of history per deal that entered its stage; ``before``: the stage it left
        and since when it was there."""
        rows = []
        for deal in self:
            left, since = before.get(deal.id, (False, None))
            days = (deal.date_stage - since).total_seconds() / 86400 if since else 0.0
            rows.append({
                "deal_id": deal.id, "pipeline_id": deal.pipeline_id.id, "from_stage_id": left,
                "to_stage_id": deal.stage_id.id, "user_id": self.env.uid,
                "date": deal.date_stage, "days": round(max(days, 0.0), 2), "value": deal.value,
            })  # fmt: skip
        self.env["crm.deal.stage_change"].sudo().create(rows)

    # ------------------------------------------------------------ actions
    @api.private
    def _close(self, kind: str, reason_id: Any = False, note: str | None = None) -> None:
        """Win or lose the deals: each enters its pipeline's stage of that kind."""
        for pipeline in self.mapped("pipeline_id"):
            stage = pipeline._stage(kind)
            if not stage:
                raise UserError(_("%s has no stage for closed deals of this kind.", pipeline.name))
            deals = self.filtered(lambda d, pipeline=pipeline: d.pipeline_id == pipeline)
            deals.write({"stage_id": stage.id, "close_reason_id": reason_id or False,
                         "close_note": note or False})  # fmt: skip

    @api.private
    def _open_close(self, outcome: str) -> dict[str, Any]:
        action = self.env["sys.action"].load_action("crm.action_close")
        context = {"active_ids": self.ids, "default_outcome": outcome}
        return {**action, "context": context}

    @api.batch_action("Won", icon="check-circle", sequence=1)
    @api.readonly
    def action_won(self) -> dict[str, Any]:
        """Ask why the deals are won, and win them."""
        return self._open_close("won")

    @api.batch_action("Lost", icon="close", sequence=2)
    @api.readonly
    def action_lost(self) -> dict[str, Any]:
        """Ask why the deals are lost, and lose them."""
        return self._open_close("lost")

    def action_reopen(self) -> bool:
        """Closed deals go back to the stage they were closed from."""
        self.check_access("write")
        changes = self.env["crm.deal.stage_change"].sudo()
        for deal in self.filtered(lambda d: d.kind != "open"):
            left = changes.search(
                [("deal_id", "=", deal.id), ("from_stage_id.kind", "=", "open"),
                 ("from_stage_id.pipeline_id", "=", deal.pipeline_id.id)], limit=1
            ).from_stage_id  # fmt: skip
            stage = left if left.active else deal.pipeline_id._stage()
            deal.write({"stage_id": stage.id})
        return True

    @api.onchange("contact_id")
    def _onchange_contact(self) -> None:
        """A person's company is the organization."""
        if self.contact_id.parent_id and not self.organization_id:
            self.organization_id = self.contact_id.parent_id
        if self.contact_id and not self.name:
            self.name = (self.organization_id or self.contact_id).name

    @api.onchange("user_id")
    def _onchange_user(self) -> None:
        """An owner works for their team."""
        if self.user_id and self.pipeline_id.team_id != self.team_id:
            self.team_id = self._teams_of([self.user_id.id]).get(self.user_id.id) or self.team_id

    @api.onchange("pipeline_id")
    def _onchange_pipeline(self) -> None:
        if self.pipeline_id and self.stage_id.pipeline_id != self.pipeline_id:
            self.stage_id = self.pipeline_id._stage()

    # ------------------------------------------------------------ views
    @view(id="deal_kanban", type="kanban")
    def _view_kanban(self) -> Any:
        return ui.kanban(
            ui.div(ui.field("name"), class_="md-card-title"),
            ui.field("organization_id", invisible="not organization_id"),
            ui.field("contact_id", invisible="not contact_id or organization_id"),
            ui.div(ui.field("value"), ui.field("expected_close", invisible="not expected_close"),
                   class_="md-card-meta"),
            ui.div(
                ui.field("is_stale", widget="badge", options={"tone": "amber"},
                         invisible="not is_stale"),
                ui.field("label_ids", widget="many2many_tags", invisible="not label_ids",
                         options={"color_field": "color"}),
                class_="md-card-tags", invisible="not label_ids and not is_stale",
            ),
            ui.div(ui.field("activity_summary"), ui.field("activity_state", widget="badge"),
                   invisible="not activity_state", class_="md-card-meta"),
            ui.div(ui.field("priority", widget="priority"),
                   ui.field("user_id", widget="many2one_avatar"), class_="md-card-meta"),
            default_group_by="stage_id",
            sum=["value", "weighted_value"],
        )  # fmt: skip

    @view(id="deal_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("name"), ui.field("organization_id"), ui.field("contact_id", optional="hide"),
            ui.field("stage_id"), ui.field("value", sum="Value"),
            ui.field("probability", optional="hide"),
            ui.field("weighted_value", sum="Weighted"), ui.field("expected_close"),
            ui.field("user_id"), ui.field("team_id", optional="hide"),
            ui.field("priority", widget="priority", optional="hide"),
            ui.field("label_ids", widget="many2many_tags", optional="hide",
                     options={"color_field": "color"}),
            ui.field("source_id", optional="hide"), ui.field("campaign_id", optional="hide"),
            ui.field("activity_date", optional="show"),
            ui.field("is_stale", optional="hide"), ui.field("create_date", optional="hide"),
            ui.custom_fields(),
        )  # fmt: skip

    @view(id="deal_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(
                ui.button("action_won", string="Won", class_="md-primary",
                          invisible="kind != 'open' or not id"),
                ui.button("action_lost", string="Lost", invisible="kind != 'open' or not id"),
                ui.button("action_reopen", string="Reopen", invisible="kind == 'open' or not id"),
                ui.field("stage_id", widget="statusbar", options={"clickable": True},
                         domain="[('pipeline_id', '=', pipeline_id)]"),
            ),
            ui.sheet(
                ui.stat_buttons(),
                ui.group(
                    ui.group(
                        ui.field("name", placeholder="What it is about"),
                        ui.field("organization_id", widget="many2one_avatar",
                                 options={"image": "image"},
                                 context="{'default_is_company': True}"),
                        ui.field("contact_id", widget="many2one_avatar",
                                 options={"image": "image"},
                                 context="{'default_parent_id': organization_id}"),
                        ui.field("contact_email", widget="email", invisible="not contact_id"),
                        ui.field("contact_phone", widget="phone", invisible="not contact_id"),
                        name="who",
                    ),
                    ui.group(
                        ui.field("amount"),
                        ui.field("recurring_amount"),
                        ui.field("recurring_period", invisible="not recurring_amount"),
                        ui.field("currency_id"),
                        ui.field("value", invisible="not value"),
                        ui.field("probability", readonly="kind != 'open'"),
                        ui.field("weighted_value", invisible="not value"),
                        ui.field("expected_close"),
                        name="worth",
                    ),
                ),
                ui.group(
                    ui.group(ui.field("user_id", widget="many2one_avatar"), ui.field("team_id"),
                             ui.field("priority", widget="priority"),
                             ui.field("label_ids", widget="many2many_tags",
                                      options={"color_field": "color"}),
                             ui.custom_fields(), name="work"),
                    ui.group(ui.field("pipeline_id"),
                             ui.field("forecast_category", readonly="kind != 'open'"),
                             ui.field("is_stale", widget="badge", invisible="not is_stale"),
                             ui.field("date_stage", invisible="not date_stage"),
                             ui.field("date_closed", invisible="not date_closed"),
                             ui.field("close_reason_id", invisible="kind == 'open'",
                                      domain="[('outcome', '=', kind)]"),
                             ui.field("close_note", invisible="kind == 'open'"),
                             name="where"),
                ),
                ui.notebook(
                    ui.page("Notes", ui.field("description", nolabel=True), name="notes"),
                    ui.page("Source", ui.group(
                        ui.group(ui.field("campaign_id"), ui.field("source_id"),
                                 ui.field("channel_id"), name="attribution"),
                        ui.group(ui.field("attribution_term"), ui.field("attribution_content"),
                                 ui.field("attribution_url"), ui.field("attribution_referrer"),
                                 name="link"),
                    ), name="source"),
                    ui.page("History", ui.field("change_ids", ui.list(
                        ui.field("date"), ui.field("from_stage_id"), ui.field("to_stage_id"),
                        ui.field("days"), ui.field("value"), ui.field("user_id"),
                    ), nolabel=True, readonly=True), name="history"),
                    ui.page("Other", ui.group(ui.field("company_id"), ui.field("date_open"),
                                              ui.field("active"),
                                              name="other"), name="other"),
                ),
            ),
            ui.chatter(),
        )  # fmt: skip

    @view(id="deal_activity", type="activity")
    def _view_activity(self) -> Any:
        return ui.activity(ui.field("organization_id"), ui.field("value"))

    @view(id="deal_calendar", type="calendar")
    def _view_calendar(self) -> Any:
        return ui.calendar(
            ui.field("organization_id"), ui.field("value"), ui.field("stage_id", filter=True),
            date_start="expected_close", color="stage_id",
        )  # fmt: skip

    @view(id="deal_pivot", type="pivot")
    def _view_pivot(self) -> Any:
        return ui.pivot(
            ui.field("user_id"), ui.field("stage_id", role="column"),
            ui.field("value", role="measure"),
        )  # fmt: skip

    @view(id="deal_graph", type="graph")
    def _view_graph(self) -> Any:
        return ui.graph(ui.field("stage_id"), ui.field("value", role="measure"))

    @view(id="deal_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name", filter_domain="['|', '|', ('name', 'ilike', self), "
                                           "('organization_id.name', 'ilike', self), "
                                           "('contact_id.name', 'ilike', self)]"),
            ui.field("organization_id"), ui.field("contact_id"), ui.field("user_id"),
            ui.field("stage_id"), ui.field("label_ids"), ui.field("source_id"),
            ui.field("campaign_id"),
            ui.custom_fields(),
            ui.filter("mine", "My deals", domain="[('user_id', '=', uid)]"),
            ui.filter("my_team", "My team",
                      domain="['|', ('team_id.member_ids.user_id', '=', uid), "
                             "('team_id.leader_id', '=', uid)]"),
            ui.filter("unassigned", "Unassigned", domain=[("user_id", "=", False)]),
            ui.separator(),
            ui.filter("current", "Current", domain=[("is_current", "=", True)]),
            ui.filter("open", "Open", domain=[("kind", "=", "open")]),
            ui.filter("won", "Won", domain=[("kind", "=", "won")]),
            ui.filter("lost", "Lost", domain=[("kind", "=", "lost")]),
            ui.separator(),
            ui.filter("closing", "Closing this month", domain=[("closes_this_month", "=", True)]),
            ui.filter("stale", "Stale", domain=[("is_stale", "=", True)]),
            ui.filter("late", "Late activities", domain=[("activity_state", "=", "overdue")]),
            ui.filter("my_activities", "My activities",
                      domain="[('activity_user_ids', 'in', [uid])]"),
            ui.separator(),
            ui.filter("archived", "Archived", domain=[("active", "=", False)]),
            ui.group_by("stage_id"), ui.group_by("user_id"), ui.group_by("team_id"),
            ui.group_by("pipeline_id"), ui.group_by("organization_id"), ui.group_by("source_id"),
            ui.group_by("campaign_id"), ui.group_by("close_reason_id"),
            ui.group_by("expected_close"), ui.group_by("create_date", "Created"),
        )  # fmt: skip


def _month(day: date) -> tuple[date, date]:
    """The first day of the month of ``day``, and of the next one."""
    first = day.replace(day=1)
    return first, (first + timedelta(days=32)).replace(day=1)


def _emptied(value: Any) -> bool:
    """No value, as opposed to 0."""
    return value is None or value is False or value == ""
