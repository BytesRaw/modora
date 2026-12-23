# SPDX-License-Identifier: Apache-2.0
"""An empty JSON field is NULL. It was stored as the JSON value `null`, which a search for empty
fields did not find. Every module's tables are done here, once: base is part of every upgrade
of all modules, and its scripts run before the other modules load their data."""

import logging
from typing import Any

import sqlalchemy as sa

_logger = logging.getLogger(__name__)


def migrate(env: Any, version: str) -> None:
    for model in env.registry.models.values():
        if model._abstract:
            continue
        table = env[model._name]._sa_table
        for field in model._fields.values():
            if field.type != "json" or not field.column or field.required:
                continue
            column = table.c[field.name]
            stmt = sa.update(table).where(sa.cast(column, sa.Text()) == "null")
            count = env.cr.execute(stmt.values({field.name: sa.null()})).rowcount
            if count:
                _logger.info("%s.%s: %d empty values are NULL now", model._name, field.name, count)
