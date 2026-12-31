# SPDX-License-Identifier: Apache-2.0
"""Formatting values for people: numbers, amounts, dates and field values, per language.

Used by reports (:mod:`modora.report`) and mail templates. Languages are ``sys.lang`` codes
(``en_US``, ``fr_FR``); formats come from Unicode CLDR through Babel.
"""

from __future__ import annotations

from datetime import date, datetime
from functools import lru_cache
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from babel import Locale, UnknownLocaleError
from babel import dates as babel_dates
from babel import numbers as babel_numbers

if TYPE_CHECKING:
    from modora.orm.models import BaseModel

__all__ = [
    "format_amount",
    "format_date",
    "format_datetime",
    "format_field",
    "format_number",
    "locale_of",
]


@lru_cache(maxsize=64)
def locale_of(lang: str | None) -> Locale:
    """The Babel locale of a language code (``en_US`` when unknown)."""
    try:
        return Locale.parse(lang or "en_US")
    except (UnknownLocaleError, ValueError):
        return Locale.parse("en_US")


def format_number(
    value: float | int | None, digits: int | None = None, lang: str | None = None
) -> str:
    """``1234.5`` → ``1,234.50`` (with ``digits=2``), grouped as the language does."""
    if value is None or value is False:
        return ""
    if digits is None:
        if isinstance(value, int):
            return babel_numbers.format_decimal(value, locale=locale_of(lang))
        return babel_numbers.format_decimal(value, format="#,##0.###", locale=locale_of(lang))
    pattern = "#,##0" + ("." + "0" * digits if digits > 0 else "")
    return babel_numbers.format_decimal(value, format=pattern, locale=locale_of(lang))


def format_amount(value: float | int | None, currency: Any = None, lang: str | None = None) -> str:
    """An amount with its currency: ``format_amount(7.5, usd)`` → ``$7.50``.

    ``currency`` is a ``locale.currency`` record, an ISO code or ``None`` (a plain number with
    two decimals).
    """
    if value is None or value is False:
        return ""
    code = getattr(currency, "name", currency) if currency else None
    digits = getattr(currency, "decimal_places", None) if currency is not None else None
    if not code or not isinstance(code, str):
        return format_number(value, 2 if digits is None else int(digits), lang)
    kwargs: dict[str, Any] = {"locale": locale_of(lang)}
    if isinstance(digits, int):
        kwargs["currency_digits"] = False
        kwargs["format"] = "¤#,##0" + ("." + "0" * digits if digits > 0 else "")
    return babel_numbers.format_currency(value, code, **kwargs)


def format_date(value: date | str | None, lang: str | None = None, format: str = "medium") -> str:
    """``date(2026, 3, 1)`` → ``Mar 1, 2026`` (``format``: short, medium, long, or a pattern)."""
    if not value:
        return ""
    if isinstance(value, str):
        value = date.fromisoformat(value[:10])
    if isinstance(value, datetime):
        value = value.date()
    return babel_dates.format_date(value, format=format, locale=locale_of(lang))


def format_datetime(
    value: datetime | str | None,
    lang: str | None = None,
    tz: str | None = None,
    format: str = "medium",
) -> str:
    """A naive UTC datetime shown in time zone ``tz`` (default UTC)."""
    if not value:
        return ""
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    try:
        zone = ZoneInfo(tz or "UTC")
    except (KeyError, ValueError):
        zone = ZoneInfo("UTC")
    if value.tzinfo is None:
        value = value.replace(tzinfo=ZoneInfo("UTC"))
    return babel_dates.format_datetime(
        value.astimezone(zone), format=format, locale=locale_of(lang)
    )


def _label(record: BaseModel, label: Any) -> str:
    """The label of a value in the language of the record's environment, as the client shows it."""
    from modora.tools.i18n import registry_catalog

    text = str(label)
    return registry_catalog(record.env.registry, record.env.lang).get(text, text)


def format_field(record: BaseModel, name: str) -> str:
    """The value of field ``name`` of one record, as text for people (``""`` when empty)."""
    record.ensure_one()
    field: Any = record._fields[name]
    value: Any = record[name]
    lang = record.env.lang
    kind = field.type
    if kind == "boolean":
        return _label(record, "Yes" if value else "No")
    if _is_empty(value):
        return ""
    if kind in ("many2one", "one2many", "many2many"):
        return ", ".join(value.mapped("display_name"))
    if kind == "selection":
        return _label(record, dict(field.get_values(record)).get(value, value))
    if kind == "monetary":
        currency_field = getattr(field, "currency_field", None) or "currency_id"
        currency = record[currency_field] if currency_field in record._fields else None
        return format_amount(value, currency or None, lang)
    if kind == "float":
        digits = getattr(field, "digits", None)
        return format_number(value, _decimals(value, digits[1]) if digits else None, lang)
    if kind == "integer":
        return format_number(int(value), None, lang)
    if kind == "date":
        return format_date(value, lang)
    if kind == "datetime":
        return format_datetime(value, lang, record.env.context.get("tz"))
    if kind in ("binary", "json"):
        return ""
    return str(value)


def _decimals(value: float, most: int) -> int:
    """How many decimals a number with up to ``most`` of them shows: two (as the screens do),
    or as many as it has."""
    text = f"{value:.{most}f}".rstrip("0")
    return max(min(most, 2), len(text.partition(".")[2]))


def _is_empty(value: Any) -> bool:
    return value is None or value is False
