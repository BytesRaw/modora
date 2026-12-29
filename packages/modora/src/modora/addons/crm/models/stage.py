# SPDX-License-Identifier: Apache-2.0
"""The stages of a pipeline: what a deal needs to enter one, and what it takes from it."""

from __future__ import annotations

from typing import Any

from modora import _, ui, view
from modora.exceptions import UserError, ValidationError
from modora.orm import api, fields, models

from ..domains import check_domains, read_domain

KINDS = [("open", "Open"), ("won", "Won"), ("lost", "Lost")]
FORECAST = [
    ("pipeline", "Pipeline"),
    ("best", "Best case"),
    ("commit", "Commit"),
    ("closed", "Closed"),
]
SEEN_BY = ("company_id", "user_id", "team_id")
"""The columns of a deal that decide who sees it."""
SHOWN = 5
"""Deals named by a gate's message; it counts the others."""


class CrmPipelineStage(models.Model):
    _name = "crm.pipeline.stage"
    _description = "Pipeline stage"
    _custom_fields = True
    _order = "pipeline_id, sequence, id"

    name = fields.Char(required=True, translate=True)
    pipeline_id = fields.Many2one("crm.pipeline", string="Pipeline", required=True,
                                  ondelete="cascade", index=True)  # fmt: skip
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    kind = fields.Selection(KINDS, default="open", required=True,
                            help="Won and lost stages close the deals that enter them.")  # fmt: skip
    probability = fields.Float(string="Probability (%)", default=10, digits=(5, 2),
                               help="Of deals in this stage, until somebody sets their own.")  # fmt: skip
    forecast_category = fields.Selection(FORECAST, string="Forecast", default="pipeline",
                                         help="Of deals in this stage, until somebody sets "
                                         "their own.")  # fmt: skip
    stale_days = fields.Integer(string="Stale after (days)", default=0,
                                help="Deals that stay longer are marked. 0: never.")  # fmt: skip
    required_field_ids = fields.Many2many(
        "sys.model.field", string="Required fields", domain=[("model", "=", "crm.deal")],
        help="What a deal needs to enter the stage.",
    )  # fmt: skip
    condition = fields.Text(help="Deals enter the stage when they match this domain, e.g. "
                            "[('value', '>', 0)].")  # fmt: skip
    condition_message = fields.Char(string="Say", translate=True,
                                    help="What a deal that does not match is told.")  # fmt: skip

    cadence_id = fields.Many2one(
        "mail.cadence", string="Cadence", ondelete="set null", domain=[("model", "=", "crm.deal")],
        help="Starts on the deals that enter the stage, and stops when they leave it.",
    )  # fmt: skip

    _probability_range = models.Constraint(
        "probability >= 0 AND probability <= 100", "A probability is between 0 and 100."
    )
    _stale_positive = models.Constraint("stale_days >= 0", "A number of days cannot be negative.")

    @api.constrains("condition")
    def _check_condition(self) -> None:
        check_domains(self, "condition")

    @api.constrains("required_field_ids")
    def _check_required_fields(self) -> None:
        for stage in self.sudo():
            if any(field.model != "crm.deal" for field in stage.required_field_ids):
                raise ValidationError(_("%s: choose fields of deals.", stage.name))

    @staticmethod
    def _of_kind(vals: dict[str, Any]) -> dict[str, Any]:
        """A closed stage has the probability and the forecast its kind means."""
        if vals.get("kind") == "won":
            return {**vals, "probability": 100, "forecast_category": "closed", "stale_days": 0}
        if vals.get("kind") == "lost":
            return {**vals, "probability": 0, "forecast_category": False, "stale_days": 0}
        return vals

    def create(self, vals_list: Any) -> Any:
        return super().create([self._of_kind(vals) for vals in vals_list])

    def write(self, vals: Any) -> bool:
        self.check_access("write")
        deals = self.env["crm.deal"].sudo().with_context(active_test=False)
        if "kind" in vals or "pipeline_id" in vals:
            moved = self.filtered(
                lambda s: (
                    s.kind != vals.get("kind", s.kind)
                    or s.pipeline_id.id != vals.get("pipeline_id", s.pipeline_id.id)
                )
            )
            if moved and deals.search_count([("stage_id", "in", moved.ids)], limit=1):
                raise UserError(_("%s has deals: move them to another stage first.",
                                  ", ".join(moved.mapped("name"))))  # fmt: skip
        result = super().write(self._of_kind(vals))
        followed = {name for name in ("probability", "forecast_category") if name in vals}
        if followed:
            deals._stage_defaults_changed(self, followed)
        return result

    def unlink(self) -> bool:
        self.check_access("unlink")
        changes = self.env["crm.deal.stage_change"].sudo()
        used = changes.search(["|", ("to_stage_id", "in", self.ids),
                               ("from_stage_id", "in", self.ids)], limit=1)  # fmt: skip
        if used:
            stage = used.to_stage_id if used.to_stage_id in self else used.from_stage_id
            raise UserError(_("Deals were in %s: archive it instead.", stage.name))
        return super().unlink()

    @api.private
    def _lacking(self, deals: Any) -> dict[int, str]:
        """``{deal id: what it needs}`` for each of ``deals`` that may not be in this stage."""
        self.ensure_one()
        stage = self.sudo()
        lacking: dict[int, list[str]] = {}
        for field in stage.required_field_ids:
            if field.name not in deals._fields:  # left with a module
                continue
            for deal in deals:
                if not deal[field.name] and deals._fields[field.name].type != "boolean":
                    lacking.setdefault(deal.id, []).append(field.string or field.name)
        needs = {id_: _("needs %s", ", ".join(names)) for id_, names in lacking.items()}
        domain = read_domain(self.env, stage.condition)
        if domain:
            told = stage.condition_message or _("does not meet the conditions of the stage")
            for deal in deals - deals.sudo().filtered_domain(domain).with_env(deals.env):
                needs[deal.id] = f"{needs[deal.id]}; {told}" if deal.id in needs else told
        return needs

    @api.private
    def _furthest(self) -> Any:
        """Of these stages of one pipeline, the one that is nearest to won; lost is none."""
        open_or_won = self.filtered(lambda stage: stage.kind != "lost")
        return max(open_or_won, key=lambda s: (s.kind == "won", s.sequence, s.id),
                   default=self.browse())  # fmt: skip

    @api.private
    def _check_gate(self, deals: Any) -> None:
        """Raise one error that says what each of ``deals`` lacks to be in this stage."""
        needs = self._lacking(deals)
        if not needs:
            return
        refused = deals.filtered(lambda d: d.id in needs)
        lines = [f"{deal.name}: {needs[deal.id]}" for deal in refused[:SHOWN]]
        if len(refused) > SHOWN:
            lines.append(_("and %s more", len(refused) - SHOWN))
        raise ValidationError(_("Not ready for %s.", self.name) + "\n" + "\n".join(lines))

    @view(id="stage_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("sequence", widget="handle"), ui.field("name"),
                       ui.field("pipeline_id"), ui.field("kind"), ui.field("probability"),
                       ui.field("forecast_category"), ui.field("stale_days"), ui.custom_fields())  # fmt: skip

    @view(id="stage_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(
            ui.group(
                ui.group(ui.field("name"), ui.field("kind"),
                         ui.field("probability", invisible="kind != 'open'"),
                         ui.field("forecast_category", invisible="kind != 'open'"),
                         name="main"),
                ui.group(ui.field("pipeline_id", invisible="pipeline_id", required=True),
                         ui.field("stale_days", invisible="kind != 'open'"),
                         ui.field("cadence_id", invisible="kind != 'open'",
                                  context="{'default_model': 'crm.deal'}"),
                         ui.field("active"), name="limits"),
            ),
            ui.group(
                ui.field("required_field_ids", widget="many2many_tags",
                         options={"no_create": True}),
                ui.field("condition"), ui.field("condition_message",
                                                invisible="not condition"), ui.custom_fields(),
                string="To enter it", name="gate",
            ),
        ))  # fmt: skip
