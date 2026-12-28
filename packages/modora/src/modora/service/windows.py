# SPDX-License-Identifier: Apache-2.0
"""Windows services. Each runs ``host.py`` with the Python below the environment, which starts
Modora and starts it again when it ends, under an account of its own (``NT SERVICE\\<name>``) that
can use nothing but the files it is given here."""

from __future__ import annotations

import ctypes
import json
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from modora.service import MARK, Manager, ServiceError, State, Unit, call, tail

KEY = r"SYSTEM\CurrentControlSet\Services\{}\Parameters"
HOST = Path(__file__).with_name("host.py")
RUNNING, STOPPED = 4, 1


def _base_python() -> str:
    """The Python below the virtual environment: the one in it starts another process, and
    Windows only talks to the process it started."""
    return getattr(sys, "_base_executable", None) or sys.executable


def account_of(name: str) -> str:
    return rf"NT SERVICE\{name}"


class WindowsServices(Manager):
    # ------------------------------------------------------------ what is written
    def _log(self, unit: Unit) -> Path:
        folder = unit.writes[0] if unit.writes else unit.directory
        return folder / "logs" / f"{unit.name}.log"

    def _grants(self, unit: Unit) -> list[tuple[Path, str]]:
        """What the account may do with which files."""
        rights: dict[Path, str] = {}
        environment = Path(unit.python).parent.parent
        for path in (environment, Path(_base_python()).parent, HOST.parent.parent, *unit.reads):
            rights[path] = "RX"
        rights[unit.config] = "R"
        for path in unit.writes:
            rights[path] = "M"
        return list(rights.items())

    def _icacls(self, unit: Unit) -> list[list[str]]:
        account = account_of(unit.name)
        return [
            ["icacls", str(path), "/grant",
             f"{account}:{'' if path == unit.config else '(OI)(CI)'}{right}", "/Q"]
            for path, right in self._grants(unit)
        ]  # fmt: skip

    def _create(self, unit: Unit) -> list[str]:
        program = subprocess.list2cmdline([_base_python(), "-I", "-S", str(HOST), unit.name])
        return ["sc.exe", "create", unit.name, "binPath=", program, "start=", "delayed-auto",
                "obj=", account_of(unit.name), "DisplayName=", unit.description]  # fmt: skip

    def _failure(self, unit: Unit) -> list[str]:
        return ["sc.exe", "failure", unit.name, "reset=", "86400",
                "actions=", "restart/3000/restart/3000/restart/3000"]  # fmt: skip

    def _parameters(self, unit: Unit) -> dict[str, Any]:
        return {
            "written": MARK,
            "command": unit.command,
            "directory": str(unit.directory),
            "environment": {"MODORA_CONFIG": str(unit.config)},
            "log": str(self._log(unit)),
            "stop_seconds": unit.stop_seconds,
            "granted": [str(path) for path, _ in self._grants(unit)],
        }

    def text(self, unit: Unit) -> str:
        commands = [self._create(unit), self._failure(unit), *self._icacls(unit)]
        parameters = json.dumps(self._parameters(unit), indent=2)
        return "\n".join([
            f"# {unit.name}", *map(subprocess.list2cmdline, commands),
            rf"# HKLM\{KEY.format(unit.name)}, Modora =", parameters, "",
        ])  # fmt: skip

    # ------------------------------------------------------------ accounts
    def account_name(self, wanted: str | None) -> str | None:
        return None  # each service has its own

    def account(self, wanted: str | None) -> str | None:
        if wanted:
            raise ServiceError(r"each service has its own account on Windows (NT SERVICE\<name>)")
        return None

    # ------------------------------------------------------------ what was written
    def _need_rights(self) -> None:
        windll = getattr(ctypes, "windll")  # noqa: B009 (other systems have none)
        if not windll.shell32.IsUserAnAdmin():
            raise ServiceError("run this in a terminal opened with 'Run as administrator'")

    def _read(self, name: str) -> dict[str, Any] | None:
        if sys.platform != "win32":
            return None
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, KEY.format(name)) as key:
                return json.loads(winreg.QueryValueEx(key, "Modora")[0])
        except FileNotFoundError:
            return None

    def _write(self, name: str, parameters: dict[str, Any]) -> None:
        if sys.platform != "win32":
            return
        import winreg

        with winreg.CreateKey(winreg.HKEY_LOCAL_MACHINE, KEY.format(name)) as key:
            winreg.SetValueEx(key, "Modora", 0, winreg.REG_SZ, json.dumps(parameters))

    def _ours(self, name: str) -> dict[str, Any]:
        found = self._read(name)
        if found is None:
            raise ServiceError(f"the service {name} was not installed by modora")
        return found

    # ------------------------------------------------------------ commands
    def install(self, unit: Unit) -> None:
        self._need_rights()
        if self._query(unit.name) is not None:
            self._ours(unit.name)
            self.uninstall(unit.name)
        for path in unit.writes:
            path.mkdir(parents=True, exist_ok=True)
        self._log(unit).parent.mkdir(parents=True, exist_ok=True)
        call(self._create(unit))
        self._write(unit.name, self._parameters(unit))
        call(["sc.exe", "description", unit.name, f"{unit.description}. {MARK}"])
        call(self._failure(unit))
        for command in self._icacls(unit):
            call(command)

    def uninstall(self, name: str) -> None:
        self._need_rights()
        granted = self._ours(name).get("granted", [])
        self.stop(name)
        for path in granted:  # while the name of the account still means something
            call(["icacls", path, "/remove", account_of(name), "/Q"], check=False)
        call(["sc.exe", "delete", name])
        until = time.monotonic() + 30
        while self._query(name) is not None and time.monotonic() < until:
            time.sleep(0.2)

    def start(self, name: str) -> None:
        self._need_rights()
        if (self._query(name) or (0, 0))[0] == RUNNING:
            return
        call(["sc.exe", "start", name])
        self._wait(name, RUNNING, 60)

    def stop(self, name: str) -> None:
        self._need_rights()
        if (self._query(name) or (STOPPED, 0))[0] == STOPPED:
            return
        call(["sc.exe", "stop", name])
        self._wait(name, STOPPED, self._ours(name).get("stop_seconds", 40) + 20)

    def _wait(self, name: str, state: int, seconds: float) -> None:
        until = time.monotonic() + seconds
        while (self._query(name) or (0, 0))[0] != state:
            if time.monotonic() > until:
                raise ServiceError(f"{name} does not {'start' if state == RUNNING else 'stop'}")
            time.sleep(0.2)

    def _query(self, name: str) -> tuple[int, int] | None:
        """The state and process id Windows has for a service (``sc.exe`` answers in the language
        of the system, so it is asked directly); ``None``: there is none."""
        if sys.platform != "win32":
            return None
        from ctypes import wintypes

        api = ctypes.WinDLL("advapi32", use_last_error=True)
        api.OpenSCManagerW.restype = api.OpenServiceW.restype = wintypes.HANDLE
        api.OpenServiceW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD]
        api.CloseServiceHandle.argtypes = [wintypes.HANDLE]
        api.QueryServiceStatusEx.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]  # fmt: skip
        manager = api.OpenSCManagerW(None, None, 0x0001)  # SC_MANAGER_CONNECT
        if not manager:
            raise ServiceError(f"no access to the services: error {ctypes.get_last_error()}")
        try:
            service = api.OpenServiceW(manager, name, 0x0004)  # SERVICE_QUERY_STATUS
            if not service:
                return None
            try:
                status = (wintypes.DWORD * 9)()  # SERVICE_STATUS_PROCESS
                needed = wintypes.DWORD()
                size = ctypes.sizeof(status)
                if not api.QueryServiceStatusEx(service, 0, status, size, ctypes.byref(needed)):
                    raise ServiceError(f"{name}: error {ctypes.get_last_error()}")
                return status[1], status[7]
            finally:
                api.CloseServiceHandle(service)
        finally:
            api.CloseServiceHandle(manager)

    def state(self, name: str) -> State:
        found = self._query(name)
        if found is None or self._read(name) is None:
            return State(installed=False)
        return State(True, found[0] == RUNNING, found[1] or None, at_boot=True)

    def logs(self, names: Sequence[str], lines: int, follow: bool) -> None:
        tail([Path(self._ours(name)["log"]) for name in names], lines, follow)
