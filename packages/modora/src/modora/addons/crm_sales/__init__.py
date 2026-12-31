# SPDX-License-Identifier: Apache-2.0
"""The ``crm_sales`` addon: deals make quotations, and orders win deals (ARCHITECTURE §5.10)."""

from . import models
from .hooks import switched_on

__all__ = ["models", "switched_on"]
