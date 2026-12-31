# SPDX-License-Identifier: Apache-2.0
"""A boolean that an upgrade added stayed empty in the records of before, which reads as no even
where its default is yes: buttons and reports were missing from lists and forms, and an archive
mark hid its records. They get the default. Every module's tables are done here, once."""

import logging
from typing import Any

import sqlalchemy as sa

_logger = logging.getLogger(__name__)


def migrate(env: Any, version: str) -> None:
    for model in env.registry.models.values():
        if model._abstract or model._virtual:
            continue
        table = env[model._name]._sa_table
        for field in model._fields.values():
            if field.type != "boolean" or not field.column or field.default is not True:
                continue
            column = table.c[field.name]
            stmt = sa.update(table).where(column.is_(None)).values({field.name: True})
            count = env.cr.execute(stmt).rowcount
            if count:
                _logger.info("%s.%s: %d empty values are yes now", model._name, field.name, count)
