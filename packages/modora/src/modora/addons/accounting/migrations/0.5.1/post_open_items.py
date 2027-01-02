# SPDX-License-Identifier: Apache-2.0
"""What customers and suppliers owe is open from now on, also what was posted before."""

from typing import Any

from modora.addons.accounting.demo.settled import PAID
from modora.tools import sql


def migrate(env: Any, version: str) -> None:
    env.cr.execute(sql(
        "UPDATE accounting_account SET open_items = (kind IN ('receivable', 'payable'))"
        " WHERE open_items IS NULL"
    ))  # fmt: skip
    env.flush_all()
    # nothing is settled yet: what was posted on these accounts is open
    env.cr.execute(sql("UPDATE accounting_entry_line SET open_amount = 0, open_foreign = 0"))
    env.cr.execute(sql(
        "UPDATE accounting_entry_line SET open_amount = balance,"
        " open_foreign = coalesce(foreign_amount, 0) WHERE state = 'posted'"
        " AND account_id IN (SELECT id FROM accounting_account WHERE open_items)"
    ))  # fmt: skip
    env.cr.execute(sql(
        "UPDATE accounting_entry_line SET is_open = (open_amount <> 0 OR open_foreign <> 0)"
    ))  # fmt: skip
    env.invalidate_all(flush=False)
    _settle_samples(env)


def _settle_samples(env: Any) -> None:
    """The sample payments settle their invoices, as in new sample books."""

    def sample(name: str) -> Any:
        return env.ref(f"accounting.{name}", raise_if_not_found=False)

    gain, loss = sample("account_4950"), sample("account_6950")
    if not (gain and loss):
        return
    company = gain.company_id
    if not (company.exchange_gain_account_id or company.exchange_loss_account_id):
        company.write({"exchange_gain_account_id": gain.id, "exchange_loss_account_id": loss.id})
    for owed, payment in PAID:
        entry, paid = sample(f"entry_{owed}"), sample(f"entry_{payment}")
        if entry and paid and not paid.match_count:
            entry._settle_with(paid)
