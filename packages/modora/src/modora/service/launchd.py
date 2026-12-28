# SPDX-License-Identifier: Apache-2.0
"""Services with launchd (macOS): daemons when installed with sudo, else agents of the person."""

from __future__ import annotations

import os
import plistlib
import re
import time
from collections.abc import Sequence
from pathlib import Path

from modora.service import MARK, Manager, ServiceError, State, Unit, call, is_ours, tail, write
from modora.service.posix import is_root, lookup, prepare


class Launchd(Manager):
    def __init__(self, *, system: bool | None = None, folder: Path | None = None,
                 logs: Path | None = None) -> None:  # fmt: skip
        self.system = is_root() if system is None else system
        top = Path("/Library") if self.system else Path.home() / "Library"
        self.folder = folder or top / ("LaunchDaemons" if self.system else "LaunchAgents")
        self.log_folder = logs or top / "Logs/Modora"

    def _path(self, name: str) -> Path:
        return self.folder / f"{name}.plist"

    def _log(self, name: str) -> Path:
        return self.log_folder / f"{name}.log"

    @property
    def _domain(self) -> str:
        return "system" if self.system else f"gui/{os.getuid()}"  # type: ignore[attr-defined]

    # ------------------------------------------------------------ what is written
    def content(self, unit: Unit) -> str:
        job = {
            "Label": unit.name,
            "ProgramArguments": unit.command,
            "EnvironmentVariables": {"MODORA_CONFIG": str(unit.config)},
            "WorkingDirectory": str(unit.directory),
            "RunAtLoad": True,
            "KeepAlive": True,
            "ThrottleInterval": 5,
            "ExitTimeOut": unit.stop_seconds,
            "ProcessType": "Interactive",  # not slowed down like work in the background
            "StandardOutPath": str(self._log(unit.name)),
            "StandardErrorPath": str(self._log(unit.name)),
        }
        if self.system:
            job["UserName"] = unit.user
        first, rest = plistlib.dumps(job, sort_keys=False).decode().split("\n", 1)
        return f"{first}\n<!-- {MARK} -->\n{rest}"

    def text(self, unit: Unit) -> str:
        return f"# {self._path(unit.name)}\n{self.content(unit)}"

    # ------------------------------------------------------------ accounts
    def account_name(self, wanted: str | None) -> str | None:
        return (wanted or os.environ.get("SUDO_USER") or "USER") if self.system else None

    def account(self, wanted: str | None) -> str | None:
        if not self.system:
            if wanted:
                raise ServiceError("only root can choose the account: use sudo")
            return None
        user = wanted or os.environ.get("SUDO_USER")
        if not user:
            raise ServiceError("name the account the services run as with --run-as")
        ids = lookup(user)
        if ids is None:
            raise ServiceError(f"there is no account {user}")
        if ids[0] == 0:
            raise ServiceError("a service that answers the network must not run as root")
        return user

    # ------------------------------------------------------------ commands
    def install(self, unit: Unit) -> None:
        if not is_ours(self._path(unit.name)):
            write(self._path(unit.name), "")  # says why not, before anything changes
        prepare(unit)
        self.log_folder.mkdir(parents=True, exist_ok=True)
        log = self._log(unit.name)
        log.touch(mode=0o640)
        ids = lookup(unit.user) if unit.user else None
        if ids:
            os.chown(log, *ids)  # type: ignore[attr-defined]
        if self._loaded(unit.name) is not None:  # it is read when it is loaded
            self.stop(unit.name)
        write(self._path(unit.name), self.content(unit))
        call(["launchctl", "enable", f"{self._domain}/{unit.name}"])

    def uninstall(self, name: str) -> None:
        path = self._path(name)
        if not is_ours(path):
            raise ServiceError(f"{path} was not written by modora")
        self.stop(name)
        path.unlink(missing_ok=True)

    def _loaded(self, name: str) -> str | None:
        """What launchd says of a loaded job."""
        done = call(["launchctl", "print", f"{self._domain}/{name}"], check=False)
        return done.stdout if done.returncode == 0 else None

    def start(self, name: str) -> None:
        if self._loaded(name) is not None:
            call(["launchctl", "kickstart", f"{self._domain}/{name}"])
            return
        for attempt in range(10):  # right after a stop, launchd may still be busy with it
            done = call(["launchctl", "bootstrap", self._domain, str(self._path(name))],
                        check=attempt == 9)  # fmt: skip
            if done.returncode == 0:
                return
            time.sleep(1)

    def stop(self, name: str) -> None:
        if self._loaded(name) is None:
            return
        call(["launchctl", "bootout", f"{self._domain}/{name}"], check=False)
        until = time.monotonic() + 90
        while self._loaded(name) is not None:
            if time.monotonic() > until:
                raise ServiceError(f"{name} does not stop")
            time.sleep(0.2)

    def state(self, name: str) -> State:
        path = self._path(name)
        if not path.exists():
            return State(installed=False)
        said = self._loaded(name) or ""
        pid = re.search(r"^\s*pid = (\d+)", said, re.MULTILINE)
        at_boot = bool(plistlib.loads(path.read_bytes()).get("RunAtLoad"))
        return State(True, pid is not None, int(pid[1]) if pid else None, at_boot)

    def logs(self, names: Sequence[str], lines: int, follow: bool) -> None:
        tail([self._log(name) for name in names], lines, follow)
