# SPDX-License-Identifier: Apache-2.0
"""ISO 3166-1 countries and their first-level ISO 3166-2 subdivisions (pycountry), with each
country's currency from CLDR (Babel)."""

import pycountry
from babel.numbers import get_territory_currencies

from modora.data import record, ref

_CURRENCIES = {currency.alpha_3 for currency in pycountry.currencies}


def _currency(alpha_2: str):
    for code in get_territory_currencies(alpha_2, tender=True, non_tender=False):
        if code in _CURRENCIES:
            return ref(f"currency_{code}")
    return None


_countries = sorted(pycountry.countries, key=lambda c: c.alpha_2)

RECORDS = [
    record(
        f"country_{country.alpha_2}",
        "locale.country",
        name=getattr(country, "common_name", None) or country.name,
        official_name=getattr(country, "official_name", None),
        code=country.alpha_2,
        code3=country.alpha_3,
        numeric_code=country.numeric,
        currency_id=_currency(country.alpha_2),
    )
    for country in _countries
]

RECORDS += [
    record(
        f"state_{state.code.replace('-', '_')}",
        "locale.country.state",
        country_id=ref(f"country_{state.country_code}"),
        name=state.name,
        code=state.code.split("-", 1)[1],
        type=state.type,
    )
    for state in sorted(pycountry.subdivisions, key=lambda s: s.code)
    if state.parent_code is None
]
