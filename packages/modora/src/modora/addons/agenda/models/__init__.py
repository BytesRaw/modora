# SPDX-License-Identifier: Apache-2.0
"""Models of the ``agenda`` addon."""

from modora.addons.agenda.models.activity import MailActivityAgenda
from modora.addons.agenda.models.attendee import AgendaAttendee
from modora.addons.agenda.models.contact import ContactAgenda
from modora.addons.agenda.models.device import MailDeviceAgenda
from modora.addons.agenda.models.event import AgendaEvent
from modora.addons.agenda.models.feed import AgendaFeed, AgendaFeedLink
from modora.addons.agenda.models.message import MailMessageAgenda
from modora.addons.agenda.models.series import AgendaSeries

__all__ = [
    "AgendaAttendee",
    "AgendaEvent",
    "AgendaFeed",
    "AgendaFeedLink",
    "AgendaSeries",
    "ContactAgenda",
    "MailActivityAgenda",
    "MailDeviceAgenda",
    "MailMessageAgenda",
]
