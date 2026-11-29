# SPDX-License-Identifier: Apache-2.0
"""Views of the ``base`` models shown in the Settings app (users, groups, companies, modules,
parameters)."""

from __future__ import annotations

from typing import Any

from modora import models, ui, view


class UserViews(models.Model):
    _inherit = "auth.user"

    @view(id="user_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("name"), ui.field("login"), ui.field("email"), ui.field("company_id"),
            default_order="name",
        )  # fmt: skip

    @view(id="user_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("name"), ui.field("login"), ui.field("email"), name="identity"),
                    ui.group(ui.field("company_id"), ui.field("lang"), ui.field("tz"),
                             ui.field("theme"), ui.field("active"), name="preferences"),
                ),
                ui.notebook(
                    ui.page("Access rights",
                            ui.group(ui.field("group_ids", widget="many2many_tags"), name="groups"),
                            name="access"),
                    ui.page("Companies",
                            ui.group(ui.field("company_ids", widget="many2many_tags"),
                                     name="companies"),
                            name="companies"),
                ),
            )
        )  # fmt: skip

    @view(id="user_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field(
                "name", filter_domain="['|', ('name', 'ilike', self), ('login', 'ilike', self)]"
            ),
            ui.field("email"),
            ui.filter("archived", "Archived", domain=[("active", "=", False)]),
            ui.group_by("company_id"),
        )


class GroupViews(models.Model):
    _inherit = "auth.group"

    @view(id="group_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("name"), ui.field("category"), ui.field("comment"))

    @view(id="group_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(ui.field("name"), ui.field("category"), ui.field("comment"), name="main"),
                ui.notebook(
                    ui.page("Users", ui.field("user_ids", widget="many2many_tags"), name="users"),
                    ui.page("Inherited groups", ui.field("implied_ids", widget="many2many_tags"),
                            name="implied"),
                ),
            )
        )  # fmt: skip

    @view(id="group_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(ui.field("name"), ui.field("category"), ui.group_by("category"))


class CompanyViews(models.Model):
    _inherit = "org.company"

    @view(id="company_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("sequence", widget="handle"), ui.field("name"), ui.field("parent_id"),
            ui.field("email"), ui.field("phone"),
        )  # fmt: skip

    @view(id="company_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("name"), ui.field("parent_id"), ui.field("company_registry"),
                             name="main"),
                    ui.group(ui.field("logo", widget="image"), ui.field("email"),
                             ui.field("phone"), ui.field("website"), name="contact"),
                ),
                ui.notebook(
                    ui.page("Branches",
                            ui.field("child_ids", ui.list(ui.field("name"), ui.field("email")),
                                     nolabel=True),
                            name="branches"),
                ),
            )
        )  # fmt: skip

    @view(id="company_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(ui.field("name"), ui.field("email"), ui.group_by("parent_id"))


class ModuleViews(models.Model):
    _inherit = "sys.module"

    @view(id="module_kanban", type="kanban")
    def _view_kanban(self) -> Any:
        return ui.kanban(
            ui.div(ui.field("title"), class_="md-card-title"),
            ui.field("summary"),
            ui.div(ui.field("name"), ui.field("state", widget="badge"), class_="md-card-meta"),
            create=False,
        )

    @view(id="module_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("title"), ui.field("name"), ui.field("category"), ui.field("version"),
            ui.field("state", widget="badge"),
            default_order="name", create=False,
        )  # fmt: skip

    @view(id="module_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("title"), ui.field("name"), ui.field("summary"),
                             ui.field("category"), name="main"),
                    ui.group(ui.field("version"), ui.field("state", widget="badge"),
                             ui.field("author"), ui.field("website"), ui.field("license"),
                             name="details"),
                ),
                ui.notebook(
                    ui.page("Description", ui.field("description", nolabel=True),
                            name="description"),
                    ui.page("Dependencies",
                            ui.field("dependency_ids", ui.list(ui.field("name")), nolabel=True),
                            name="dependencies"),
                ),
            ),
            create=False,
        )  # fmt: skip

    @view(id="module_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field(
                "title", filter_domain="['|', ('title', 'ilike', self), ('name', 'ilike', self)]"
            ),
            ui.field("category"),
            ui.filter("installed", "Installed", domain=[("state", "=", "installed")]),
            ui.filter("not_installed", "Not installed", domain=[("state", "=", "uninstalled")]),
            ui.group_by("category"),
            ui.group_by("state"),
        )


class ConfigViews(models.Model):
    _inherit = "sys.config"

    @view(id="config_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("key"), ui.field("value"), default_order="key")

    @view(id="config_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(ui.group(ui.field("key"), ui.field("value"), name="main")))

    @view(id="config_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(ui.field("key"), ui.field("value"))


class JobViews(models.Model):
    _inherit = "sys.job"

    @view(id="job_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("name"), ui.field("model"), ui.field("method"), ui.field("user_id"),
            ui.field("eta"), ui.field("retry"), ui.field("state", widget="badge"),
            create=False,
        )  # fmt: skip

    @view(id="job_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(
                ui.button("requeue", string="Run again",
                          invisible="state not in ('failed', 'cancelled', 'done')"),
                ui.button("cancel", string="Cancel", invisible="state not in ('pending', 'failed')"),
                ui.field("state", widget="statusbar"),
            ),
            ui.sheet(
                ui.group(
                    ui.group(ui.field("name"), ui.field("model"), ui.field("method"),
                             ui.field("record_ids"), ui.field("user_id"), ui.field("company_id"),
                             name="call"),
                    ui.group(ui.field("queue"), ui.field("priority"), ui.field("eta"),
                             ui.field("retry"), ui.field("max_retries"), ui.field("date_started"),
                             ui.field("date_done"), ui.field("worker"), ui.field("cron_id"),
                             name="run"),
                ),
                ui.notebook(
                    ui.page("Arguments", ui.group(ui.field("args"), ui.field("kwargs"),
                                                  ui.field("context"), name="arguments"),
                            name="arguments"),
                    ui.page("Result", ui.group(ui.field("result"), name="result"), name="result"),
                    ui.page("Error", ui.field("exc_info", nolabel=True), name="error"),
                ),
            ),
            create=False,
        )  # fmt: skip

    @view(id="job_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name"), ui.field("model"), ui.field("method"), ui.field("uuid"),
            ui.filter("pending", "Pending", domain=[("state", "=", "pending")]),
            ui.filter("failed", "Failed", domain=[("state", "=", "failed")]),
            ui.filter("done", "Done", domain=[("state", "=", "done")]),
            ui.group_by("state"), ui.group_by("queue"), ui.group_by("model"),
        )  # fmt: skip


class CronViews(models.Model):
    _inherit = "sys.cron"

    @view(id="cron_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("name"), ui.field("model"), ui.field("method"), ui.field("interval_number"),
            ui.field("interval_type"), ui.field("nextcall"), ui.field("active"),
        )  # fmt: skip

    @view(id="cron_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("run_now", string="Run now")),
            ui.sheet(
                ui.group(
                    ui.group(ui.field("name"), ui.field("model"), ui.field("method"),
                             ui.field("args"), ui.field("user_id"), name="call"),
                    ui.group(ui.field("interval_number"), ui.field("interval_type"),
                             ui.field("nextcall"), ui.field("lastcall"), ui.field("priority"),
                             ui.field("max_retries"), ui.field("active"), name="schedule"),
                ),
                ui.notebook(
                    ui.page("Runs", ui.field("job_ids", ui.list(
                        ui.field("date_done"), ui.field("state"), ui.field("retry")),
                        nolabel=True, readonly=True), name="runs"),
                ),
            )
        )  # fmt: skip

    @view(id="cron_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name"), ui.field("model"),
            ui.filter("archived", "Archived", domain=[("active", "=", False)]),
        )  # fmt: skip
