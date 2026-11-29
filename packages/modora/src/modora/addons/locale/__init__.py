# SPDX-License-Identifier: Apache-2.0
"""The ``locale`` addon: countries, states, currencies and exchange rates.

Codes and names come from ISO 3166 / 3166-2 / 4217 through pycountry; currency symbols,
decimal places and each country's currency from Unicode CLDR through Babel.
"""

from typing import Any

from . import models, views

__all__ = ["models", "post_init", "views"]


def post_init(env: Any) -> None:
    """Give the companies that have none the default currency (USD)."""
    usd = env.ref("locale.currency_USD")
    companies = (
        env["org.company"].with_context(active_test=False).search([("currency_id", "=", None)])
    )
    if companies:
        companies.write({"currency_id": usd.id})
    usd.active = True
