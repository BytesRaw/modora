# SPDX-License-Identifier: Apache-2.0
"""Cadences: ordered steps of activities (call, then email two days later, …) run on records.

``records.cadence_start(cadence)`` plans the first step's activity on every record matching the
cadence's domain, in one batch. When a step's activity is done, the next step is planned after
its delay (days, or business hours of the company's working schedule); a record that no longer
matches the domain leaves the cadence instead, then and in the hourly check
(:meth:`MailCadence._cron_check`). Each step assigns its activity by a rule: whoever started the
cadence, a user field of the record, or a given user.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from typing import Any

from modora import _, ui, view
from modora.addons.mail.models.activity_kind import DELAY_UNITS, deadline_after
from modora.exceptions import UserError, ValidationError
from modora.orm import api, fields, models
from modora.tools.expr import ExpressionError, safe_eval

ASSIGNEES = [
    ("starter", "Who started the cadence"),
    ("field", "A user field of the record"),
    ("user", "A given user"),
]


class MailCadence(models.Model):
    _name = "mail.cadence"
    _description = "Cadence"
    _order = "name, id"

    name = fields.Char(required=True, translate=True)
    active = fields.Boolean(default=True)
    model = fields.Char(required=True, index=True, help="Model of the records, e.g. crm.deal.")
    domain = fields.Text(help="Records stay in the cadence while they match this domain, "
                         "e.g. [('stage_id.kind', '=', 'open')].")  # fmt: skip
    step_ids = fields.One2many("mail.cadence.step", "cadence_id", string="Steps", copy=True)
    step_count = fields.Integer(string="Steps", compute="_compute_step_count")
    description = fields.Text()

    @api.depends("step_ids")
    def _compute_step_count(self) -> None:
        for cadence in self:
            cadence.step_count = len(cadence.step_ids)

    @api.constrains("model", "domain")
    def _check_model(self) -> None:
        for cadence in self:
            if cadence.model not in self.env:
                raise ValidationError(
                    _(
                        "Cadence {cadence}: unknown model {model!r}.",
                        cadence=cadence.name,
                        model=cadence.model,
                    )
                )
            if "activity_schedule" not in dir(type(self.env[cadence.model])):
                raise ValidationError(
                    _(
                        "Cadence {cadence}: {model} records have no activities (the model does not inherit mail.thread).",
                        cadence=cadence.name,
                        model=cadence.model,
                    )
                )
            try:
                domain = cadence._domain()
                self.env[cadence.model].sudo().search_count(domain, limit=1)
            except (ExpressionError, ValueError, KeyError) as exc:
                raise ValidationError(
                    _("Cadence {cadence}: invalid domain ({exc}).", cadence=cadence.name, exc=exc)
                ) from None

    @api.private
    def _domain(self) -> list[Any]:
        """The domain as a list, evaluated like access rules (``uid``, ``user``, ...)."""
        self.ensure_one()
        if not self.domain or not self.domain.strip():
            return []
        names = self.env["sys.access"].sudo()._eval_names(self.env.uid)
        domain = safe_eval(self.domain, names)
        if not isinstance(domain, list | tuple):
            raise ValueError("a domain is a list")
        return list(domain)

    @api.private
    def _matching(self, records: Any) -> Any:
        """The records that match the domain (one query)."""
        self.ensure_one()
        domain = self._domain()
        return records.sudo().filtered_domain(domain).with_env(records.env) if domain else records

    @api.private
    def _steps(self) -> list[Any]:
        self.ensure_one()
        return list(self.step_ids.sorted(lambda s: (s.sequence, s.id)))

    @api.private
    def _next_step(self, step: Any) -> Any:
        steps = self._steps()
        for index, current in enumerate(steps):
            if current.id == step.id:
                return steps[index + 1] if index + 1 < len(steps) else None
        return None

    @api.private
    def _open_activities(self, res_ids: list[int] | None = None) -> Any:
        domain: list[Any] = [("cadence_id", "in", self.ids)]
        if res_ids is not None:
            domain.append(("res_id", "in", res_ids))
        return self.env["mail.activity"].sudo().search(domain)

    @api.private
    def _cron_check(self) -> int:
        """Stop the cadences of records that left their domain; returns how many left."""
        left = 0
        for cadence in self.sudo().search([("domain", "!=", False)]):
            activities = cadence._open_activities()
            if not activities:
                continue
            records = (
                self.env[cadence.model]
                .sudo()
                .browse(list(dict.fromkeys(activities.mapped("res_id"))))
                .exists()
            )
            leaving = records - cadence._matching(records)
            if leaving:
                left += leaving.cadence_stop(cadence.id, reason="left")
        return left

    @view(id="cadence_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("name"), ui.field("model"), ui.field("step_count"))

    @view(id="cadence_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(
            ui.group(ui.group(ui.field("name"), ui.field("model"), name="main"),
                     ui.group(ui.field("domain"), name="domain")),
            ui.notebook(
                ui.page("Steps", ui.field("step_ids", ui.list(
                    ui.field("sequence", widget="handle"), ui.field("kind_id"),
                    ui.field("summary"), ui.field("delay_count"), ui.field("delay_unit"),
                    ui.field("assignee"), ui.field("assignee_field"), ui.field("user_id"),
                    editable="bottom",
                ), nolabel=True), name="steps"),
                ui.page("Description", ui.field("description", nolabel=True),
                        name="description"),
            ),
        ))  # fmt: skip

    @view(id="cadence_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(ui.field("name"), ui.field("model"), ui.group_by("model"))


class MailCadenceStep(models.Model):
    _name = "mail.cadence.step"
    _description = "Cadence step"
    _order = "cadence_id, sequence, id"
    _rec_name = "summary"

    cadence_id = fields.Many2one("mail.cadence", string="Cadence", required=True,
                                 ondelete="cascade", index=True)  # fmt: skip
    sequence = fields.Integer(default=10)
    kind_id = fields.Many2one("mail.activity.kind", string="Activity", required=True,
                              ondelete="restrict")  # fmt: skip
    summary = fields.Char(translate=True, help="Empty: the activity kind's summary.")
    note = fields.Text()
    delay_count = fields.Integer(string="Due after", default=0,
                                 help="After the cadence starts (first step) or after the "
                                 "previous step is done.")  # fmt: skip
    delay_unit = fields.Selection(DELAY_UNITS, string="Unit", default="days", required=True)
    assignee = fields.Selection(ASSIGNEES, default="starter", required=True)
    assignee_field = fields.Char(help="With 'A user field of the record': the field, e.g. "
                                 "user_id.")  # fmt: skip
    user_id = fields.Many2one("auth.user", string="User", ondelete="set null")

    @api.constrains("assignee", "assignee_field", "user_id")
    def _check_assignee(self) -> None:
        for step in self:
            model = self.env.get(step.cadence_id.model)
            if step.assignee == "field":
                field = model._fields.get(step.assignee_field or "") if model is not None else None
                if field is None or field.type != "many2one" or field.comodel_name != "auth.user":
                    raise ValidationError(
                        _(
                            "Cadence step {step}: {assignee_field!r} is not a user field of the cadence's model.",
                            step=step.display_name,
                            assignee_field=step.assignee_field,
                        )
                    )
            if step.assignee == "user" and not step.user_id:
                raise ValidationError(
                    _("Cadence step {step}: choose the user.", step=step.display_name)
                )

    def _compute_display_name(self) -> None:
        for step in self:
            step.display_name = step.summary or step.kind_id.display_name or f"#{step.id}"

    @api.private
    def _assignees(self, records: Any, starters: Mapping[int, int]) -> dict[int, int]:
        """The user each record's activity goes to (``starters``: who started it, by record)."""
        self.ensure_one()
        result: dict[int, int] = {}
        for record in records.sudo():
            uid: Any = None
            if self.assignee == "user":
                uid = self.user_id.id
            elif self.assignee == "field" and self.assignee_field:
                uid = record[self.assignee_field].id
            result[record.id] = uid or starters.get(record.id) or self.env.uid
        return result

    @api.private
    def _plan(self, records: Any, starters: Mapping[int, int]) -> Any:
        """Create this step's activity on every record (one ``create``)."""
        self.ensure_one()
        if not records:
            return self.env["mail.activity"]
        assignees = self._assignees(records, starters)
        deadline = deadline_after(self.env, self.delay_count, self.delay_unit)
        summary = self.summary or self.kind_id.summary or self.kind_id.name
        activities = self.env["mail.activity"].sudo().create([
            {"res_model": records._name, "res_id": record_id, "kind_id": self.kind_id.id,
             "summary": summary, "note": self.note or False, "date_deadline": deadline,
             "user_id": assignees[record_id], "cadence_id": self.cadence_id.id,
             "cadence_step_id": self.id, "cadence_starter_id": starters.get(record_id) or False}
            for record_id in records.ids
        ])  # fmt: skip
        records._notify_thread("mail.activity/changed", {})
        return activities


def advance(env: Any, done: Any) -> None:
    """After the cadence activities ``done`` (superuser recordset) are done: plan the next step
    on the records still matching their cadence, stop it on the others, in one batch per step."""
    by_step: dict[Any, list[Any]] = defaultdict(list)
    for activity in done:
        if activity.cadence_step_id:
            by_step[activity.cadence_step_id].append(activity)
    for step, activities in by_step.items():
        cadence = step.cadence_id
        if cadence.model not in env:
            continue
        records = (
            env[cadence.model]
            .sudo()
            .browse(list(dict.fromkeys(a.res_id for a in activities)))
            .exists()
        )
        staying = cadence._matching(records)
        leaving = records - staying
        if leaving:
            leaving._cadence_log(cadence, "left")
        following = cadence._next_step(step)
        if following is None:
            if staying:
                staying._cadence_log(cadence, "finished")
            continue
        starters = {a.res_id: a.cadence_starter_id.id for a in activities}
        following._plan(staying, starters)


def resolve_cadence(env: Any, cadence: Any) -> Any:
    """A cadence from a record, an id or an external id."""
    if isinstance(cadence, str):
        found = env.ref(cadence, raise_if_not_found=False)
    elif isinstance(cadence, int):
        found = env["mail.cadence"].browse(cadence).exists()
    else:
        found = cadence
    if not found or getattr(found, "_name", None) != "mail.cadence":
        raise UserError(_("Cadence {cadence} not found.", cadence=cadence))
    return found
