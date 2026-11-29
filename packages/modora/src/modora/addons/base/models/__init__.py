# SPDX-License-Identifier: Apache-2.0
"""Framework models of the ``base`` addon.

The module loader collects model definitions automatically; ``MODELS`` lists them in load order
for tests that build a registry by hand.
"""

from modora.addons.base.models.auth import AuthGroup, AuthUser
from modora.addons.base.models.org_company import OrgCompany
from modora.addons.base.models.sys_access import SysAccess
from modora.addons.base.models.sys_attachment import SysAttachment
from modora.addons.base.models.sys_bus import SysBus
from modora.addons.base.models.sys_config import SysConfig
from modora.addons.base.models.sys_external_id import SysExternalId
from modora.addons.base.models.sys_lang import SysLang
from modora.addons.base.models.sys_model import SysModel, SysModelField
from modora.addons.base.models.sys_module import SysModule, SysModuleDependency
from modora.addons.base.models.sys_sequence import SysSequence
from modora.addons.base.models.sys_session import SysApiKey, SysSession
from modora.addons.base.models.sys_ui import SysAction, SysMenu
from modora.addons.base.models.sys_view import SysView

MODELS = [
    AuthGroup,
    AuthUser,
    OrgCompany,
    SysAccess,
    SysAttachment,
    SysBus,
    SysConfig,
    SysExternalId,
    SysLang,
    SysModel,
    SysModelField,
    SysModule,
    SysModuleDependency,
    SysSequence,
    SysSession,
    SysApiKey,
    SysAction,
    SysMenu,
    SysView,
]

__all__ = [
    "MODELS",
    "AuthGroup",
    "AuthUser",
    "OrgCompany",
    "SysAccess",
    "SysAction",
    "SysApiKey",
    "SysAttachment",
    "SysBus",
    "SysConfig",
    "SysExternalId",
    "SysLang",
    "SysMenu",
    "SysModel",
    "SysModelField",
    "SysModule",
    "SysModuleDependency",
    "SysSequence",
    "SysSession",
    "SysView",
]
