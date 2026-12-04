# SPDX-License-Identifier: Apache-2.0
"""Models of the ``mail`` addon."""

from modora.addons.mail.models.activity import MailActivity
from modora.addons.mail.models.bus import SysBusThreads
from modora.addons.mail.models.follower import MailFollower
from modora.addons.mail.models.message import MailMessage
from modora.addons.mail.models.message_change import MailMessageChange
from modora.addons.mail.models.template import MailTemplate
from modora.addons.mail.models.thread import MailThread

__all__ = [
    "MailActivity",
    "MailFollower",
    "MailMessage",
    "MailMessageChange",
    "MailTemplate",
    "MailThread",
    "SysBusThreads",
]
