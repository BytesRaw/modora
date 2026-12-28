# SPDX-License-Identifier: Apache-2.0
"""Services with systemd: of the system when installed by root, else of the person."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path

from modora.service import MARK, Manager, ServiceError, State, Unit, call, is_ours, write
from modora.service.posix import is_root, lookup, prepare

ACCOUNT = "modora"
"""The account services of the system run as: made when it is missing."""


def _quote(argument: str) -> str:
    """An argument of ``ExecStart``: ``%`` and ``$`` mean something to systemd."""
    argument = argument.replace("%", "%%").replace("$", "$$")
    if re.fullmatch(r"[^\s\"'\\;]+", argument):
        return argument
    return '"' + argument.replace("\\", "\\\\").replace('"', '\\"') + '"'


class Systemd(Manager):
    def __init__(self, *, system: bool | None = None, folder: Path | None = None) -> None:
        self.system = is_root() if system is None else system
        if folder is None:
            home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
            folder = Path("/etc/systemd/system") if self.system else home / "systemd/user"
        self.folder = folder

    def _path(self, name: str) -> Path:
        return self.folder / f"{name}.service"

    def _systemctl(self, *arguments: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        return call(["systemctl", *(() if self.system else ("--user",)), *arguments], check=check)

    # ------------------------------------------------------------ what is written
    def content(self, unit: Unit) -> str:
        config = str(unit.config).replace("%", "%%").replace("\\", "\\\\").replace('"', '\\"')
        lines = [f"# {MARK}", "[Unit]", f"Description={unit.description}"]
        if self.system:
            lines += ["After=network-online.target postgresql.service",
                      "Wants=network-online.target"]  # fmt: skip
        lines += ["StartLimitIntervalSec=0", "", "[Service]"]
        if self.system:
            lines.append(f"User={unit.user}")
        lines += [
            f'Environment="MODORA_CONFIG={config}"',
            f"WorkingDirectory={str(unit.directory).replace('%', '%%')}",
            f"ExecStart={' '.join(map(_quote, unit.command))}",
            "Restart=always",
            "RestartSec=3",
            "# the server stops its worker processes itself",
            "KillMode=mixed",
            f"TimeoutStopSec={unit.stop_seconds}",
            "NoNewPrivileges=true",
        ]
        if self.system:
            lines += ["PrivateTmp=true", "ProtectSystem=full"]
        target = "multi-user.target" if self.system else "default.target"
        return "\n".join([*lines, "", "[Install]", f"WantedBy={target}", ""])

    def text(self, unit: Unit) -> str:
        return f"# {self._path(unit.name)}\n{self.content(unit)}"

    # ------------------------------------------------------------ accounts
    def account_name(self, wanted: str | None) -> str | None:
        return (wanted or ACCOUNT) if self.system else None

    def account(self, wanted: str | None) -> str | None:
        if not self.system:
            if wanted:
                raise ServiceError("only root can choose the account: use sudo")
            return None
        user = wanted or ACCOUNT
        ids = lookup(user)
        if ids is None:
            if wanted:
                raise ServiceError(f"there is no account {user}")
            shell = shutil.which("nologin") or "/usr/sbin/nologin"
            call(["useradd", "--system", "--user-group", "--home-dir", "/var/lib/modora",
                  "--no-create-home", "--shell", shell, user])  # fmt: skip
        elif ids[0] == 0:
            raise ServiceError("a service that answers the network must not run as root")
        return user

    # ------------------------------------------------------------ commands
    def install(self, unit: Unit) -> None:
        if not is_ours(self._path(unit.name)):
            write(self._path(unit.name), "")  # says why not, before anything changes
        prepare(unit)
        write(self._path(unit.name), self.content(unit))
        self._systemctl("daemon-reload")
        self._systemctl("enable", unit.name)
        if not self.system:  # else it stops when the person signs out
            call(["loginctl", "enable-linger"], check=False)

    def uninstall(self, name: str) -> None:
        path = self._path(name)
        if not is_ours(path):
            raise ServiceError(f"{path} was not written by modora")
        self._systemctl("disable", "--now", name)
        path.unlink(missing_ok=True)
        self._systemctl("daemon-reload")
        self._systemctl("reset-failed", name, check=False)

    def start(self, name: str) -> None:
        self._systemctl("start", name)

    def stop(self, name: str) -> None:
        self._systemctl("stop", name)

    def restart(self, name: str) -> None:
        self._systemctl("restart", name)

    def state(self, name: str) -> State:
        if not self._path(name).exists():
            return State(installed=False)
        shown = self._systemctl("show", name, "-p", "ActiveState,MainPID,UnitFileState").stdout
        found = dict(line.split("=", 1) for line in shown.splitlines() if "=" in line)
        return State(
            installed=True,
            running=found.get("ActiveState") == "active",
            pid=int(found.get("MainPID") or 0) or None,
            at_boot=found.get("UnitFileState") == "enabled",
        )

    def logs(self, names: Sequence[str], lines: int, follow: bool) -> None:
        unit = "--unit" if self.system else "--user-unit"
        command = ["journalctl", "--no-pager", "--output", "cat", "--lines", str(lines)]
        for name in names:
            command += [unit, name]
        try:
            subprocess.run([*command, *(["--follow"] if follow else [])])
        except FileNotFoundError:
            raise ServiceError("journalctl was not found on this system") from None
