# SPDX-License-Identifier: Apache-2.0
"""A minimal SMTP server that keeps what it receives, for tests of outgoing email::

    with SmtpSink() as sink:
        env["sys.config"].set_param("mail.smtp_host", sink.host)
        env["sys.config"].set_param("mail.smtp_port", str(sink.port))
        ...send...
        assert sink.messages[0]["Subject"] == "Order SO00001"

It speaks enough SMTP for :mod:`smtplib` (``EHLO``/``HELO``, ``MAIL``, ``RCPT``, ``DATA``,
``RSET``, ``NOOP``, ``QUIT``), without authentication or TLS.
"""

from __future__ import annotations

import email
import email.policy
import socketserver
import threading
from dataclasses import dataclass, field
from email.message import EmailMessage
from typing import Any, Self

__all__ = ["Received", "SmtpSink"]


@dataclass
class Received:
    """One email: the envelope and the parsed message."""

    sender: str
    recipients: list[str]
    message: EmailMessage
    raw: bytes = field(repr=False, default=b"")


class _Handler(socketserver.StreamRequestHandler):
    server: _Server

    def reply(self, line: str) -> None:
        self.wfile.write(line.encode() + b"\r\n")

    def handle(self) -> None:
        self.reply("220 modora-test-smtp ready")
        sender, recipients = "", []
        while True:
            raw = self.rfile.readline()
            if not raw:
                return
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            verb = line[:4].upper()
            if verb in ("EHLO", "HELO"):
                self.reply("250-modora-test-smtp" if verb == "EHLO" else "250 ok")
                if verb == "EHLO":
                    self.reply("250-8BITMIME")
                    self.reply("250 SMTPUTF8")
            elif verb == "MAIL":
                sender, recipients = line.split(":", 1)[1].split()[0].strip("<>"), []
                self.reply("250 ok")
            elif verb == "RCPT":
                recipients.append(line.split(":", 1)[1].split()[0].strip("<>"))
                self.reply("250 ok")
            elif verb == "DATA":
                self.reply("354 end with <CRLF>.<CRLF>")
                lines = []
                while True:
                    chunk = self.rfile.readline()
                    if chunk in (b".\r\n", b".\n", b""):
                        break
                    lines.append(chunk[1:] if chunk.startswith(b"..") else chunk)
                data = b"".join(lines)
                parsed = email.message_from_bytes(data, policy=email.policy.default)
                self.server.sink._add(Received(sender, recipients, parsed, data))  # type: ignore[arg-type]
                self.reply("250 queued")
            elif verb == "RSET":
                sender, recipients = "", []
                self.reply("250 ok")
            elif verb == "NOOP":
                self.reply("250 ok")
            elif verb == "QUIT":
                self.reply("221 bye")
                return
            else:
                self.reply("502 not implemented")


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True
    sink: SmtpSink


class SmtpSink:
    """An SMTP server on ``127.0.0.1`` (a free port) collecting emails in :attr:`received`."""

    def __init__(self) -> None:
        self._server = _Server(("127.0.0.1", 0), _Handler)
        self._server.sink = self
        self.host, self.port = self._server.server_address[:2]
        self.received: list[Received] = []
        self._lock = threading.Lock()
        self._arrived = threading.Condition(self._lock)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def messages(self) -> list[EmailMessage]:
        with self._lock:
            return [item.message for item in self.received]

    def _add(self, item: Received) -> None:
        with self._arrived:
            self.received.append(item)
            self._arrived.notify_all()

    def wait(self, count: int = 1, timeout: float = 10) -> bool:
        """Wait until ``count`` emails arrived."""
        with self._arrived:
            return self._arrived.wait_for(lambda: len(self.received) >= count, timeout)

    def configure(self, env: Any) -> None:
        """Point the ``mail`` transport of ``env``'s database at this server."""
        config = env["sys.config"].sudo()
        config.set_param("mail.transport", "smtp")
        config.set_param("mail.smtp_host", str(self.host))
        config.set_param("mail.smtp_port", str(self.port))

    def start(self) -> Self:
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(self, *_: object) -> None:
        self.stop()
