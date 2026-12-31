# SPDX-License-Identifier: Apache-2.0
"""Models of the ``mail`` addon."""

from modora.addons.mail.models.activity import MailActivity
from modora.addons.mail.models.activity_kind import MailActivityKind
from modora.addons.mail.models.attachment import SysAttachmentMail
from modora.addons.mail.models.automation import AutomationActionMail, AutomationRuleMail
from modora.addons.mail.models.backup import SysBackup
from modora.addons.mail.models.bus import SysBusThreads
from modora.addons.mail.models.cadence import MailCadence, MailCadenceStep
from modora.addons.mail.models.contact import ContactMail
from modora.addons.mail.models.device import MailDevice
from modora.addons.mail.models.follower import MailFollower
from modora.addons.mail.models.inbox import MailInbox
from modora.addons.mail.models.link import MailLink, MailLinkMixin
from modora.addons.mail.models.message import MailMessage
from modora.addons.mail.models.message_change import MailMessageChange
from modora.addons.mail.models.route import MailRoute
from modora.addons.mail.models.settings import SysSettingsMail
from modora.addons.mail.models.template import MailTemplate
from modora.addons.mail.models.thread import MailThread
from modora.addons.mail.models.user import AuthUserMail

__all__ = [
    "AuthUserMail",
    "AutomationActionMail",
    "AutomationRuleMail",
    "ContactMail",
    "MailActivity",
    "MailActivityKind",
    "MailCadence",
    "MailCadenceStep",
    "MailDevice",
    "MailFollower",
    "MailInbox",
    "MailLink",
    "MailLinkMixin",
    "MailMessage",
    "MailMessageChange",
    "MailRoute",
    "MailTemplate",
    "MailThread",
    "SysAttachmentMail",
    "SysBackup",
    "SysBusThreads",
    "SysSettingsMail",
]
