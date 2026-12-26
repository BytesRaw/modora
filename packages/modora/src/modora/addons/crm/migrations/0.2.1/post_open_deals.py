# SPDX-License-Identifier: Apache-2.0
"""An open deal has no closing date: the board finds the open deals by that. One created or
written with a date kept it before."""

from typing import Any

from modora.tools import sql


def migrate(env: Any, version: str) -> None:
    env.cr.execute(
        sql(
            "UPDATE crm_deal SET date_closed = NULL WHERE kind = :kind AND date_closed IS NOT NULL"
        ),
        {"kind": "open"},
    )
