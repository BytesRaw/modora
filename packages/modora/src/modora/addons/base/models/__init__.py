# SPDX-License-Identifier: Apache-2.0
"""Framework models of the ``base`` addon.

The module loader collects model definitions automatically; ``MODELS`` lists them in load order
for tests that build a registry by hand.
"""

from modora.addons.base.models.auth import AuthGroup, AuthUser
from modora.addons.base.models.auth_account import (
    AuthPasskey,
    AuthThrottle,
    AuthToken,
    AuthUserAccount,
)
from modora.addons.base.models.auth_oidc import AuthOidcIdentity, AuthOidcProvider
from modora.addons.base.models.auth_rights import AuthRights
from modora.addons.base.models.org_company import OrgCompany
from modora.addons.base.models.org_schedule import OrgSchedule, OrgScheduleHoliday, OrgScheduleHours
from modora.addons.base.models.org_team import OrgTeam, OrgTeamMember
from modora.addons.base.models.sys_access import SysAccess
from modora.addons.base.models.sys_attachment import SysAttachment
from modora.addons.base.models.sys_audit import SysAudit
from modora.addons.base.models.sys_automation import (
    SysAutomationAction,
    SysAutomationRule,
    SysAutomationRun,
)
from modora.addons.base.models.sys_backup import SysBackup
from modora.addons.base.models.sys_bus import SysBus
from modora.addons.base.models.sys_config import SysConfig
from modora.addons.base.models.sys_cron import SysCron
from modora.addons.base.models.sys_custom_field import SysCustomField
from modora.addons.base.models.sys_defaults import SysFieldDefault, SysSavedSearch, SysUserSetting
from modora.addons.base.models.sys_error import SysError
from modora.addons.base.models.sys_event import (
    SysEvent,
    SysWebhook,
    SysWebhookDelivery,
    SysWebhookInbound,
)
from modora.addons.base.models.sys_external_id import SysExternalId
from modora.addons.base.models.sys_import import SysImport
from modora.addons.base.models.sys_job import SysJob
from modora.addons.base.models.sys_lang import SysLang
from modora.addons.base.models.sys_model import SysModel, SysModelField
from modora.addons.base.models.sys_module import SysModule, SysModuleDependency
from modora.addons.base.models.sys_presence import SysPresence
from modora.addons.base.models.sys_script import SysScript, SysScriptVersion
from modora.addons.base.models.sys_search import SysSearch
from modora.addons.base.models.sys_sequence import SysSequence
from modora.addons.base.models.sys_session import SysApiKey, SysSession
from modora.addons.base.models.sys_settings import SysSettings
from modora.addons.base.models.sys_ui import SysAction, SysMenu
from modora.addons.base.models.sys_view import SysView

MODELS = [
    SysAudit,
    SysAccess,
    AuthGroup,
    AuthUser,
    SysSession,
    SysApiKey,
    AuthToken,
    AuthThrottle,
    AuthUserAccount,
    AuthPasskey,
    AuthOidcProvider,
    AuthOidcIdentity,
    AuthRights,
    OrgCompany,
    OrgSchedule,
    OrgScheduleHours,
    OrgScheduleHoliday,
    OrgTeam,
    OrgTeamMember,
    SysAttachment,
    SysEvent,
    SysWebhook,
    SysWebhookDelivery,
    SysWebhookInbound,
    SysScript,
    SysScriptVersion,
    SysAutomationRule,
    SysAutomationAction,
    SysAutomationRun,
    SysBackup,
    SysBus,
    SysConfig,
    SysCron,
    SysCustomField,
    SysFieldDefault,
    SysSavedSearch,
    SysUserSetting,
    SysError,
    SysExternalId,
    SysImport,
    SysJob,
    SysLang,
    SysModel,
    SysModelField,
    SysModule,
    SysModuleDependency,
    SysPresence,
    SysSearch,
    SysSequence,
    SysSettings,
    SysAction,
    SysMenu,
    SysView,
]

__all__ = [
    "MODELS",
    "AuthGroup",
    "AuthOidcIdentity",
    "AuthOidcProvider",
    "AuthPasskey",
    "AuthThrottle",
    "AuthToken",
    "AuthUser",
    "AuthUserAccount",
    "OrgCompany",
    "OrgSchedule",
    "OrgScheduleHoliday",
    "OrgScheduleHours",
    "OrgTeam",
    "OrgTeamMember",
    "SysAccess",
    "SysAction",
    "SysApiKey",
    "SysAttachment",
    "SysAudit",
    "SysAutomationAction",
    "SysAutomationRule",
    "SysAutomationRun",
    "SysBus",
    "SysConfig",
    "SysCron",
    "SysCustomField",
    "SysEvent",
    "SysExternalId",
    "SysFieldDefault",
    "SysImport",
    "SysJob",
    "SysLang",
    "SysMenu",
    "SysModel",
    "SysModelField",
    "SysModule",
    "SysModuleDependency",
    "SysPresence",
    "SysSavedSearch",
    "SysScript",
    "SysScriptVersion",
    "SysSearch",
    "SysSequence",
    "SysSession",
    "SysSettings",
    "SysUserSetting",
    "SysView",
    "SysWebhook",
    "SysWebhookDelivery",
    "SysWebhookInbound",
]
