# SPDX-License-Identifier: Apache-2.0
"""Pipelines: each has its own stages and its own board in the menu."""

from __future__ import annotations

from typing import Any

from modora import _, ui, view
from modora.exceptions import UserError
from modora.orm import Command, api, fields, models

DEFAULT_STAGES = [
    {"name": "New", "kind": "open", "probability": 10, "forecast_category": "pipeline",
     "stale_days": 7},
    {"name": "Qualified", "kind": "open", "probability": 25, "forecast_category": "pipeline",
     "stale_days": 14},
    {"name": "Proposal", "kind": "open", "probability": 50, "forecast_category": "best",
     "stale_days": 14},
    {"name": "Negotiation", "kind": "open", "probability": 75, "forecast_category": "commit",
     "stale_days": 21},
    {"name": "Won", "kind": "won"},
    {"name": "Lost", "kind": "lost"},
]  # fmt: skip
VIEWS = "kanban,list,activity,calendar,pivot,graph,form"


def _default_company(model: Any) -> Any:
    return model.env.company.id or False


def _default_stages(model: Any) -> list[Any]:
    return [Command.create({**stage, "sequence": 10 * i})
            for i, stage in enumerate(DEFAULT_STAGES, 1)]  # fmt: skip


class CrmPipeline(models.Model):
    _name = "crm.pipeline"
    _description = "Pipeline"
    _custom_fields = True
    _order = "sequence, id"

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("org.company", string="Company", default=_default_company,
                                 ondelete="restrict", help="Empty: for all companies.")  # fmt: skip
    team_id = fields.Many2one("org.team", string="Team", ondelete="set null",
                              help="New deals of the pipeline go to it.")  # fmt: skip
    currency_id = fields.Many2one("locale.currency", string="Currency", ondelete="restrict",
                                  help="Of new deals. Empty: the company's.")  # fmt: skip
    stage_ids = fields.One2many("crm.pipeline.stage", "pipeline_id", string="Stages", copy=True,
                                default=_default_stages)  # fmt: skip
    action_id = fields.Many2one("sys.action", string="Window", ondelete="set null", readonly=True,
                                copy=False)  # fmt: skip
    menu_id = fields.Many2one("sys.menu", string="Menu", ondelete="set null", readonly=True,
                              copy=False)  # fmt: skip

    def create(self, vals_list: Any) -> Any:
        pipelines = super().create(vals_list)
        pipelines._keep_menu()
        return pipelines

    def write(self, vals: Any) -> bool:
        result = super().write(vals)
        if not vals.keys().isdisjoint(("name", "sequence", "active", "company_id")):
            self._keep_menu()
        return result

    def unlink(self) -> bool:
        self.check_access("unlink")
        deals = self.env["crm.deal"].sudo().with_context(active_test=False)
        used = deals.search([("pipeline_id", "in", self.ids)], limit=1).pipeline_id
        if used:
            raise UserError(_("%s has deals: archive it instead.", used.name))
        menus, actions = self.sudo().mapped("menu_id"), self.sudo().mapped("action_id")
        result = super().unlink()
        menus.unlink()
        actions.unlink()
        return result

    @api.private
    def _keep_menu(self) -> None:
        """Each pipeline has its board in the menu of the app, named and ordered like it."""
        parent = self.env.ref("crm.menu_pipelines", raise_if_not_found=False)
        if not parent:
            return
        for pipeline in self.sudo():
            if not pipeline.action_id:
                pipeline.action_id = self.env["sys.action"].sudo().create({
                    "name": pipeline.name, "res_model": "crm.deal", "view_mode": VIEWS,
                    "domain": [["pipeline_id", "=", pipeline.id]],
                    # a deal dropped on Won stays in sight, those of last year do not
                    "context": {"default_pipeline_id": pipeline.id,
                                "search_defaults": ["current"]},
                    "path": f"pipeline-{pipeline.id}",
                })  # fmt: skip
            values = {"name": pipeline.name, "sequence": pipeline.sequence,
                      "active": pipeline.active}  # fmt: skip
            pipeline.action_id.name = pipeline.name
            if pipeline.menu_id:
                pipeline.menu_id.write(values)
            else:
                pipeline.menu_id = self.env["sys.menu"].sudo().create(
                    {**values, "parent_id": parent.id, "action_id": pipeline.action_id.id}
                )  # fmt: skip

    @api.private
    def _stage(self, kind: str = "open") -> Any:
        """The first stage of a kind."""
        self.ensure_one()
        return self.sudo().stage_ids.filtered(lambda s: s.active and s.kind == kind)[:1]

    @view(id="pipeline_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("sequence", widget="handle"), ui.field("name"),
                       ui.field("team_id"), ui.field("currency_id"),
                       ui.field("company_id"), ui.custom_fields())  # fmt: skip

    @view(id="pipeline_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(
            ui.group(
                ui.group(ui.field("name"), ui.field("team_id"), ui.field("active"), ui.custom_fields(), name="main"),
                ui.group(ui.field("company_id"),
                         ui.field("currency_id", placeholder="The company's"), name="company"),
            ),
            ui.notebook(ui.page("Stages", ui.field("stage_ids", ui.list(
                ui.field("sequence", widget="handle"), ui.field("name"), ui.field("kind"),
                ui.field("probability"), ui.field("forecast_category"), ui.field("stale_days"), ui.custom_fields(),
                editable="bottom",
            ), nolabel=True), name="stages")),
        ))  # fmt: skip

    @view(id="pipeline_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name"), ui.field("team_id"),
            ui.filter("archived", "Archived", domain=[("active", "=", False)]),
            ui.group_by("company_id"), ui.custom_fields(),
        )  # fmt: skip
