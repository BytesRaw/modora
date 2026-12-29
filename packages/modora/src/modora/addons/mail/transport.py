# SPDX-License-Identifier: Apache-2.0
"""Delivering built emails, configured by ``sys.config`` parameters (per database):

==========================  =======================================================
``mail.transport``          ``smtp`` (default), ``file`` (write ``.eml`` files) or ``none``
``mail.smtp_host``          SMTP server (default ``localhost``)
``mail.smtp_port``          port (default 25, 465 with ``ssl``, 587 with ``starttls``)
``mail.smtp_encryption``    ``none`` (default), ``starttls`` or ``ssl``
``mail.smtp_user``          login, if the server needs one
``mail.smtp_password``      its password
``mail.default_from``       sender when neither the message nor its author has one
==========================  =======================================================

The ``file`` transport writes each email to ``<data_dir>/mail/<database>/`` (development, and
inspecting what would be sent).
"""

from __future__ import annotations

import smtplib
import ssl
import time
from collections.abc import Callable
from email.message import EmailMessage
from functools import partial
from pathlib import Path
from typing import Any

from modora import _
from modora.db import check_outside
from modora.exceptions import UserError

__all__ = ["deliver", "mail_folder", "mailer"]

TIMEOUT = 30


def mail_folder(env: Any) -> Path:
    """Where the ``file`` transport writes emails of the current database."""
    registry = env.registry
    if registry.data_dir is None:
        raise UserError(_("The file mail transport needs a data_dir."))
    return Path(registry.data_dir) / "mail" / registry.database.name


def deliver(env: Any, message: EmailMessage) -> None:
    """Send ``message`` with the transport the database is configured for.

    The transaction is committed first where it may be (:meth:`modora.db.Cursor.outside`): no
    database connection waits for the mail server. Note that an email was sent right after it
    and commit that (``env.cr.checkpoint()``), so that no later failure sends it again."""
    send = mailer(env)
    with env.cr.outside():
        send(message)


def mailer(env: Any) -> Callable[[EmailMessage], None]:
    """What sends an email as the database is configured now, without using the database."""
    config = env["sys.config"].sudo()
    transport = (config.get_param("mail.transport") or "smtp").lower()
    if transport == "none":
        return lambda message: None
    if transport == "file":
        return partial(_write, mail_folder(env))
    if transport != "smtp":
        raise UserError(
            _("Unknown mail transport {transport!r} (smtp, file or none).", transport=transport)
        )
    host = config.get_param("mail.smtp_host") or "localhost"
    encryption = (config.get_param("mail.smtp_encryption") or "none").lower()
    default_port = {"ssl": 465, "starttls": 587}.get(encryption, 25)
    port = int(config.get_param("mail.smtp_port") or default_port)
    user = config.get_param("mail.smtp_user")
    password = config.get_param("mail.smtp_password")
    return partial(_send, host, port, encryption, user, password or "")


def _write(folder: Path, message: EmailMessage) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    stem = message["Message-ID"].strip("<>").replace("/", "_").replace("@", "_at_")
    (folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{stem}.eml").write_bytes(bytes(message))


def _send(host: str, port: int, encryption: str, user: str | None, password: str,
          message: EmailMessage) -> None:  # fmt: skip
    check_outside("the mail server")
    context = ssl.create_default_context()
    if encryption == "ssl":
        smtp: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=TIMEOUT, context=context)
    else:
        smtp = smtplib.SMTP(host, port, timeout=TIMEOUT)
    try:
        if encryption == "starttls":
            smtp.starttls(context=context)
        if user:
            smtp.login(user, password)
        smtp.send_message(message)
    finally:
        try:
            smtp.quit()
        except smtplib.SMTPException:
            smtp.close()
