# SPDX-License-Identifier: Apache-2.0
"""Framework models of the ``base`` addon.

The module loader collects model definitions automatically; ``MODELS`` lists them in load order
for tests that build a registry by hand.
"""

from modora.addons.base.models.auth import AuthGroup, AuthUser
from modora.addons.base.models.sys_access import SysAccess
from modora.addons.base.models.sys_external_id import SysExternalId
from modora.addons.base.models.sys_model import SysModel, SysModelField
from modora.addons.base.models.sys_module import SysModule, SysModuleDependency

MODELS = [
    AuthGroup,
    AuthUser,
    SysAccess,
    SysExternalId,
    SysModel,
    SysModelField,
    SysModule,
    SysModuleDependency,
]

__all__ = [
    "MODELS",
    "AuthGroup",
    "AuthUser",
    "SysAccess",
    "SysExternalId",
    "SysModel",
    "SysModelField",
    "SysModule",
    "SysModuleDependency",
]
