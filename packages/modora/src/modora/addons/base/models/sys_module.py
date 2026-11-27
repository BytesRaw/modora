# SPDX-License-Identifier: Apache-2.0
"""The module catalogue: one ``sys.module`` row per addon known to the database."""

from __future__ import annotations

from modora.orm import fields, models

MODULE_STATES = [
    ("uninstalled", "Not installed"),
    ("installed", "Installed"),
    ("to install", "To install"),
    ("to upgrade", "To upgrade"),
    ("to remove", "To remove"),
]


class SysModule(models.Model):
    _name = "sys.module"
    _description = "Module"
    _order = "name, id"

    name = fields.Char(required=True, help="Technical name: the addon package name.")
    title = fields.Char(help="Name shown to users (the manifest's 'name').")
    summary = fields.Char()
    description = fields.Text()
    author = fields.Char()
    website = fields.Char()
    category = fields.Char()
    license = fields.Char()
    version = fields.Char(help="Installed version (empty when not installed).")
    state = fields.Selection(MODULE_STATES, default="uninstalled", required=True, index=True)
    application = fields.Boolean()
    auto_install = fields.Boolean()
    demo = fields.Boolean(help="Installed with demo data.")
    dependency_ids = fields.One2many("sys.module.dependency", "module_id", string="Dependencies")

    _name_unique = models.UniqueIndex("name", message="Module names must be unique.")


class SysModuleDependency(models.Model):
    _name = "sys.module.dependency"
    _description = "Module Dependency"
    _order = "module_id, name, id"

    module_id = fields.Many2one("sys.module", required=True, ondelete="cascade", index=True)
    name = fields.Char(required=True, help="Name of the module depended on.")
