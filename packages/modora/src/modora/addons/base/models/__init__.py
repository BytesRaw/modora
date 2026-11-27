# SPDX-License-Identifier: Apache-2.0
"""Framework models of the ``base`` addon.

``MODELS`` lists the definitions in load order. The module loader (PLAN P3) will collect them
automatically; until then registries are built from this list.
"""

from modora.addons.base.models.auth import AuthGroup, AuthUser
from modora.addons.base.models.sys_access import SysAccess
from modora.addons.base.models.sys_external_id import SysExternalId

MODELS = [AuthGroup, AuthUser, SysExternalId, SysAccess]

__all__ = ["MODELS", "AuthGroup", "AuthUser", "SysAccess", "SysExternalId"]
