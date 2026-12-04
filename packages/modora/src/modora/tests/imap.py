# SPDX-License-Identifier: Apache-2.0
"""A minimal IMAP server holding one mailbox, for tests of incoming email::

    with ImapMailbox() as mailbox:
        mailbox.configure(env)            # point mail.imap_* of env's database at it
        mailbox.add(raw_email_bytes)
        env["mail.route"]._cron_fetch()
        assert mailbox.seen() == [1]

It speaks enough IMAP4rev1 for :mod:`imaplib` (``CAPABILITY``, ``LOGIN``, ``SELECT``,
``UID SEARCH``, ``UID FETCH``, ``UID STORE``, ``NOOP``, ``CLOSE``, ``LOGOUT``), in plain text.
"""

from __future__ import annotations

import re
import shlex
import socketserver
import threading
from dataclasses import dataclass, field
from typing import Any, Self

__all__ = ["ImapMailbox", "StoredEmail"]


@dataclass
class StoredEmail:
    uid: int
    raw: bytes = field(repr=False)
    flags: set[str] = field(default_factory=set)


class _Handler(socketserver.StreamRequestHandler):
    server: _Server

    def send(self, data: bytes | str) -> None:
        self.wfile.write(data.encode() if isinstance(data, str) else data)

    def handle(self) -> None:
        box = self.server.mailbox
        self.send("* OK modora-test-imap ready\r\n")
        logged_in = False
        while True:
            raw = self.rfile.readline()
            if not raw:
                return
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            tag, _, rest = line.partition(" ")
            command, _, args = rest.partition(" ")
            command = command.upper()
            if command == "UID":
                sub, _, args = args.partition(" ")
                command = f"UID {sub.upper()}"
            if command == "CAPABILITY":
                self.send(f"* CAPABILITY IMAP4rev1 AUTH=PLAIN\r\n{tag} OK done\r\n")
            elif command == "LOGIN":
                user, password = shlex.split(args)[:2]
                logged_in = user == box.user and password == box.password
                self.send(f"{tag} OK logged in\r\n" if logged_in else f"{tag} NO bad login\r\n")
            elif command == "LOGOUT":
                self.send(f"* BYE\r\n{tag} OK bye\r\n")
                return
            elif command == "NOOP":
                self.send(f"{tag} OK\r\n")
            elif not logged_in:
                self.send(f"{tag} BAD log in first\r\n")
            elif command in ("SELECT", "EXAMINE"):
                count = len(box.snapshot())
                self.send(f"* {count} EXISTS\r\n* 0 RECENT\r\n{tag} OK [READ-WRITE] selected\r\n")
            elif command == "CLOSE":
                self.send(f"{tag} OK closed\r\n")
            elif command == "UID SEARCH":
                criteria = args.upper().split()
                found = [
                    str(item.uid)
                    for item in box.snapshot()
                    if "UNSEEN" not in criteria or "\\Seen" not in item.flags
                ]
                self.send(
                    f"* SEARCH {' '.join(found)}\r\n{tag} OK searched\r\n".replace(" \r", "\r")
                )
            elif command == "UID FETCH":
                uids = _uids(args.split(" ", 1)[0])
                for number, item in enumerate(box.snapshot(), start=1):
                    if item.uid in uids:
                        self.send(
                            f"* {number} FETCH (UID {item.uid} RFC822 {{{len(item.raw)}}}\r\n"
                        )
                        self.send(item.raw)
                        self.send(")\r\n")
                self.send(f"{tag} OK fetched\r\n")
            elif command == "UID STORE":
                uid_set, _, change = args.partition(" ")
                flags = set(re.findall(r"\\\w+", change))
                box.store(_uids(uid_set), flags, change.upper().startswith("-"))
                self.send(f"{tag} OK stored\r\n")
            else:
                self.send(f"{tag} BAD not implemented\r\n")


def _uids(value: str) -> set[int]:
    result: set[int] = set()
    for part in value.split(","):
        first, _, last = part.partition(":")
        if last:
            result.update(range(int(first), int(last) + 1))
        elif first:
            result.add(int(first))
    return result


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True
    mailbox: ImapMailbox


class ImapMailbox:
    """An IMAP server on ``127.0.0.1`` (a free port) with one folder of emails."""

    def __init__(self, user: str = "inbox@example.com", password: str = "secret") -> None:
        self.user, self.password = user, password
        self._server = _Server(("127.0.0.1", 0), _Handler)
        self._server.mailbox = self
        self.host, self.port = self._server.server_address[:2]
        self._emails: list[StoredEmail] = []
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def add(self, raw: bytes) -> int:
        """Deliver an email into the folder; returns its UID."""
        with self._lock:
            uid = len(self._emails) + 1
            self._emails.append(StoredEmail(uid, raw))
            return uid

    def snapshot(self) -> list[StoredEmail]:
        with self._lock:
            return list(self._emails)

    def store(self, uids: set[int], flags: set[str], remove: bool = False) -> None:
        with self._lock:
            for item in self._emails:
                if item.uid in uids:
                    item.flags = item.flags - flags if remove else item.flags | flags

    def seen(self) -> list[int]:
        """The UIDs of the emails marked ``\\Seen``."""
        return [item.uid for item in self.snapshot() if "\\Seen" in item.flags]

    def configure(self, env: Any) -> None:
        """Point the ``mail.imap_*`` parameters of ``env``'s database at this server."""
        config = env["sys.config"].sudo()
        config.set_param("mail.imap_host", str(self.host))
        config.set_param("mail.imap_port", str(self.port))
        config.set_param("mail.imap_encryption", "none")
        config.set_param("mail.imap_user", self.user)
        config.set_param("mail.imap_password", self.password)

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
