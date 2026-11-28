# SPDX-License-Identifier: Apache-2.0
"""ISO 4217 currencies (pycountry), with symbols and decimal places from CLDR (Babel)."""

import pycountry
from babel.numbers import get_currency_precision, get_currency_symbol

from modora.data import record


def _symbol(code: str) -> str:
    symbol = get_currency_symbol(code, locale="en")
    return symbol if symbol != code else code


RECORDS = [
    record(
        f"currency_{currency.alpha_3}",
        "locale.currency",
        name=currency.alpha_3,
        full_name=currency.name,
        numeric_code=currency.numeric,
        symbol=_symbol(currency.alpha_3),
        decimal_places=get_currency_precision(currency.alpha_3),
    )
    for currency in sorted(pycountry.currencies, key=lambda c: c.alpha_3)
]
