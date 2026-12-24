# SPDX-License-Identifier: Apache-2.0
"""The ``crm`` addon: deals from first contact to close (ARCHITECTURE §5.8)."""

from . import models
from .hooks import uninstall

__all__ = ["models", "uninstall"]
