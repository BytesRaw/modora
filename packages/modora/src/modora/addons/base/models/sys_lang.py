# SPDX-License-Identifier: Apache-2.0
"""Languages the database knows; active ones can be chosen by users."""

from __future__ import annotations

from modora import _
from modora.exceptions import ValidationError
from modora.orm import api, fields, models


class SysLang(models.Model):
    _name = "sys.lang"
    _description = "Language"
    _order = "active desc, name, id"

    name = fields.Char(required=True, help="English name of the language.")
    native_name = fields.Char(help="Name of the language in the language itself.")
    code = fields.Char(required=True, help="Locale code, e.g. en_US or pt_BR.")
    iso_code = fields.Char(help="ISO 639-1 code, e.g. en.")
    active = fields.Boolean(default=False)
    direction = fields.Selection(
        [("ltr", "Left to right"), ("rtl", "Right to left")], default="ltr", required=True
    )
    date_format = fields.Char(default="%Y-%m-%d", required=True)
    time_format = fields.Char(default="%H:%M:%S", required=True)
    decimal_point = fields.Char(default=".", required=True, trim=False)
    thousands_sep = fields.Char(default=",", trim=False)
    week_start = fields.Integer(default=1, help="First day of the week: 1 = Monday … 7 = Sunday.")

    _code_unique = models.UniqueIndex("code", message="Language codes must be unique.")

    @api.constrains("week_start")
    def _check_week_start(self) -> None:
        for lang in self:
            if not 1 <= lang.week_start <= 7:
                raise ValidationError(
                    _("Language {lang}: week start must be 1 to 7.", lang=lang.name)
                )

    @api.private
    def _active_codes(self) -> set[str]:
        """Codes of the active languages (cached per transaction)."""
        key = ("active_langs",)
        cache = self.env.transaction.access_cache
        if key not in cache:
            rows = self.sudo().search_read([("active", "=", True)], ["code"])
            cache[key] = {row["code"] for row in rows}
        return cache[key]

    def write(self, vals):  # type: ignore[override]
        self.env.transaction.access_cache.pop(("active_langs",), None)
        activated = self.filtered(lambda lang: not lang.active) if vals.get("active") else None
        result = super().write(vals)
        if (
            "active" in vals
            and not vals["active"]
            and not self.search_count([("active", "=", True)])
        ):
            raise ValidationError(_("At least one language must stay active."))
        if activated:
            activated._load_translations()
        return result

    @api.private
    def _load_translations(self, modules: list[str] | None = None) -> int:
        """Copy the data translations of the installed modules (or ``modules``) for these
        languages from the modules' ``.po`` files."""
        from modora.tools.i18n import load_record_translations

        codes = [lang.code for lang in self]
        return sum(
            load_record_translations(self.env, module, codes)
            for module in (modules or self.env.registry.modules)
        )

    def create(self, vals_list):  # type: ignore[override]
        self.env.transaction.access_cache.pop(("active_langs",), None)
        return super().create(vals_list)
