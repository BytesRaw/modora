# SPDX-License-Identifier: Apache-2.0
"""The names of countries and currencies in every language, from Unicode CLDR through Babel."""

from __future__ import annotations

from modora.orm import api, models
from modora.tools.i18n import SOURCE_LANG

_NAMED = {
    "locale.country": ("code", "name", "territories"),
    "locale.currency": ("name", "full_name", "currencies"),
}
"""Model → the field with its code, the translated one, and where Babel has the names."""


class Lang(models.Model):
    _inherit = "sys.lang"

    @api.private
    def _load_translations(self, modules: list[str] | None = None) -> int:
        changed = super()._load_translations(modules)  # type: ignore[misc]
        if modules is None or "locale" in modules:
            changed += self._load_locale_names()
        return changed

    @api.private
    def _load_locale_names(self) -> int:
        """Name the countries and currencies in these languages; names given by hand stay."""
        from babel import Locale, UnknownLocaleError

        changed = 0
        for lang in self:
            if lang.code == SOURCE_LANG:
                continue
            try:
                known = Locale.parse(lang.code)
            except (UnknownLocaleError, ValueError):
                continue
            for model, (code, field, where) in _NAMED.items():
                names = getattr(known, where)
                records = self.env[model].sudo().with_context(active_test=False).search([])
                sources = records.with_context(lang=SOURCE_LANG).mapped(field)
                for record, source in zip(
                    records.with_context(lang=lang.code), sources, strict=True
                ):
                    name = names.get(record[code])
                    if name and record[field] == source and name != source:
                        record[field] = name
                        changed += 1
        return changed
