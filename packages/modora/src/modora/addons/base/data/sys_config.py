# SPDX-License-Identifier: Apache-2.0
"""Parameters set when the database is created."""

import uuid

from modora.data import record
from modora.orm.fields import Datetime

NOUPDATE = True

RECORDS = [
    record("config_database_uuid", "sys.config", key="database.uuid", value=str(uuid.uuid4())),
    record(
        "config_database_create_date",
        "sys.config",
        key="database.create_date",
        value=Datetime.now().isoformat(sep=" "),
    ),
]
