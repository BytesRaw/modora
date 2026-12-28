# SPDX-License-Identifier: Apache-2.0
"""The time zone of a user is that of their browser until they choose one. It was UTC for everybody
who had not chosen, so UTC is taken as not chosen; it stays in use until the next sign-in."""

from typing import Any

from modora.tools import sql


def migrate(env: Any, version: str) -> None:
    env.cr.execute(sql("UPDATE auth_user SET tz = NULL WHERE tz = :utc"), {"utc": "UTC"})
