# SPDX-License-Identifier: Apache-2.0
"""What happens when the connection is switched on again."""

from __future__ import annotations

from typing import Any


def switched_on(env: Any) -> None:
    """Orders were confirmed, changed and cancelled meanwhile: deals are worth what they come
    to now. No deal is won for an order of that time: people have moved them as they saw fit."""
    groups = env["sales.order"].read_group([("deal_id", "!=", False)], ["deal_id"])
    deals = env["crm.deal"].browse([row["deal_id"] for row in groups])
    deals._recompute_value()
