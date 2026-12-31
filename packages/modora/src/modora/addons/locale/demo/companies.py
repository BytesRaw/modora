# SPDX-License-Identifier: Apache-2.0
"""The demo companies work in three currencies."""

from modora.data import record, ref

RECORDS = [
    record("base.company_harbour", "org.company", country_id=ref("country_FR"),
           currency_id=ref("currency_EUR")),
    record("base.company_harbour_jeddah", "org.company", country_id=ref("country_SA"),
           currency_id=ref("currency_SAR")),
]  # fmt: skip
