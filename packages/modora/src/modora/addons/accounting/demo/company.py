# SPDX-License-Identifier: Apache-2.0
"""Where the company of the sample books keeps exchange differences."""

from modora.data import record, ref

RECORDS = [
    record("base.main_company", "org.company",
           exchange_gain_account_id=ref("account_4950"),
           exchange_loss_account_id=ref("account_6950"),
           exchange_journal_id=ref("journal_gen")),
]  # fmt: skip
