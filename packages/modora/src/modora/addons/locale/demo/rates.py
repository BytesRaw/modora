# SPDX-License-Identifier: Apache-2.0
"""Exchange rates of the last half year, one a month (examples, not those of a market): how much
of the currency one US dollar buys."""

from datetime import timedelta

from modora.data import record, ref
from modora.orm import fields

NOUPDATE = True  # an upgrade would move the rates to its own day, and switch currencies on again

_today = fields.Date.today()
RATES = {"EUR": [0.92, 0.93, 0.915, 0.91, 0.925, 0.92], "SAR": [3.75] * 6}

RECORDS = [
    record("currency_SAR", "locale.currency", active=True),
    *[record(f"rate_{code}_{at}", "locale.currency.rate", currency_id=ref(f"currency_{code}"),
           date=f"{_today - timedelta(days=30 * at):%Y-%m-%d}", rate=rate)
    for code, rates in RATES.items() for at, rate in enumerate(rates)],
]  # fmt: skip
