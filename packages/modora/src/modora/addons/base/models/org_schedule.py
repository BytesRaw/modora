# SPDX-License-Identifier: Apache-2.0
"""Working schedules: weekly working hours in a time zone, holidays, and business-time
arithmetic for deadlines and service levels (:mod:`modora.tools.worktime`)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from modora import _, ui, view
from modora.exceptions import UserError, ValidationError
from modora.orm import api, fields, models
from modora.tools.worktime import WorkWeek, holidays_of

WEEKDAYS = [
    ("0", "Monday"), ("1", "Tuesday"), ("2", "Wednesday"), ("3", "Thursday"),
    ("4", "Friday"), ("5", "Saturday"), ("6", "Sunday"),
]  # fmt: skip


class OrgSchedule(models.Model):
    _name = "org.schedule"
    _description = "Working schedule"
    _order = "name, id"

    name = fields.Char(required=True, translate=True)
    active = fields.Boolean(default=True)
    tz = fields.Char(string="Timezone", default="UTC", required=True,
                     help="IANA time zone of the working hours, e.g. Europe/Paris.")  # fmt: skip
    company_id = fields.Many2one("org.company", string="Company",
                                 help="Empty: shared by all companies.")  # fmt: skip
    hours_ids = fields.One2many("org.schedule.hours", "schedule_id", string="Working hours",
                                copy=True)  # fmt: skip
    holiday_ids = fields.One2many("org.schedule.holiday", "schedule_id", string="Holidays",
                                  copy=True)  # fmt: skip
    weekly_hours = fields.Float(string="Hours per week", compute="_compute_weekly_hours")

    @api.depends("hours_ids.weekday", "hours_ids.hour_from", "hours_ids.hour_to")
    def _compute_weekly_hours(self) -> None:
        for schedule in self:
            hours: dict[int, list[tuple[float, float]]] = {}
            for line in schedule.hours_ids:
                hours.setdefault(int(line.weekday), []).append((line.hour_from, line.hour_to))
            schedule.weekly_hours = WorkWeek(hours).weekly_hours if hours else 0.0

    @api.constrains("tz")
    def _check_tz(self) -> None:
        from zoneinfo import available_timezones

        zones = None
        for schedule in self:
            if schedule.tz and schedule.tz != "UTC":
                zones = zones if zones is not None else available_timezones()
                if schedule.tz not in zones:
                    raise ValidationError(
                        _(
                            "{schedule}: unknown timezone {tz!r}.",
                            schedule=schedule.name,
                            tz=schedule.tz,
                        )
                    )

    @api.private
    def _work_week(self) -> WorkWeek:
        """The schedule as a :class:`~modora.tools.worktime.WorkWeek`."""
        self.ensure_one()
        hours: dict[int, list[tuple[float, float]]] = {}
        for line in self.hours_ids:
            hours.setdefault(int(line.weekday), []).append((line.hour_from, line.hour_to))
        holidays = holidays_of((h.date_from, h.date_to) for h in self.holiday_ids)
        try:
            return WorkWeek(hours, self.tz or "UTC", holidays)
        except ValueError as exc:
            raise UserError(_("{value}: {exc}", value=self.name, exc=exc)) from exc

    @api.readonly
    def add_hours(self, start: datetime | str, hours: float) -> datetime:
        """The moment ``hours`` of working time after ``start`` (UTC)."""
        week, moment = self._work_week(), _moment(start)
        try:
            return week.add_hours(moment, float(hours))
        except ValueError as exc:
            raise UserError(str(exc)) from exc

    @api.readonly
    def hours_between(self, start: datetime | str, end: datetime | str) -> float:
        """Working hours between two moments (UTC)."""
        week = self._work_week()
        return week.hours_between(_moment(start), _moment(end))

    @api.model
    @api.private
    def _default_schedule(self) -> Any:
        """The current company's schedule, else the standard one (``base.schedule_standard``)."""
        company = self.env.company
        if company and "schedule_id" in company._fields and company.schedule_id:
            return company.schedule_id
        return self.env.ref("base.schedule_standard", raise_if_not_found=False) or self.browse()

    @view(id="schedule_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("name"), ui.field("tz"), ui.field("weekly_hours"),
                       ui.field("company_id"))  # fmt: skip

    @view(id="schedule_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("name"), ui.field("tz"), name="main"),
                    ui.group(ui.field("company_id"), ui.field("weekly_hours"), name="totals"),
                ),
                ui.notebook(
                    ui.page("Working hours", ui.field("hours_ids", ui.list(
                        ui.field("weekday"), ui.field("hour_from", widget="float_time"),
                        ui.field("hour_to", widget="float_time"), editable="bottom",
                    ), nolabel=True), name="hours"),
                    ui.page("Holidays", ui.field("holiday_ids", ui.list(
                        ui.field("name"), ui.field("date_from"), ui.field("date_to"),
                        editable="bottom",
                    ), nolabel=True), name="holidays"),
                ),
            )
        )  # fmt: skip

    @view(id="schedule_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(ui.field("name"), ui.field("tz"), ui.group_by("company_id"))


def _moment(value: datetime | str) -> datetime:
    moment = fields.Datetime.to_datetime(value)
    if moment is None:
        raise UserError(_("A date and time is needed."))
    return moment


class OrgScheduleHours(models.Model):
    _name = "org.schedule.hours"
    _description = "Working hours"
    _order = "schedule_id, weekday, hour_from, id"
    _rec_name = "weekday"

    schedule_id = fields.Many2one("org.schedule", required=True, ondelete="cascade", index=True)
    weekday = fields.Selection(WEEKDAYS, required=True, default="0")
    hour_from = fields.Float(string="From", required=True, default=8.0,
                             help="Local time in hours: 8.5 is 08:30.")  # fmt: skip
    hour_to = fields.Float(string="To", required=True, default=17.0)

    @api.constrains("hour_from", "hour_to")
    def _check_hours(self) -> None:
        for line in self:
            if not 0 <= line.hour_from < line.hour_to <= 24:
                raise ValidationError(_("Working hours go from 0 to 24, and end after they start."))


class OrgScheduleHoliday(models.Model):
    _name = "org.schedule.holiday"
    _description = "Holiday"
    _order = "date_from, id"

    schedule_id = fields.Many2one("org.schedule", required=True, ondelete="cascade", index=True)
    name = fields.Char(required=True)
    date_from = fields.Date(string="First day", required=True)
    date_to = fields.Date(string="Last day", help="Empty: one day.")

    @api.constrains("date_from", "date_to")
    def _check_dates(self) -> None:
        for holiday in self:
            if holiday.date_to and holiday.date_to < holiday.date_from:
                raise ValidationError(
                    _("{holiday}: the last day is before the first.", holiday=holiday.name)
                )
