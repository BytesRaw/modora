# SPDX-License-Identifier: Apache-2.0
"""The process Windows starts for a service of ``modora service install``: it runs Modora, keeps
its log in files that do not grow for ever, starts it again when it ends, and has it finish its
work when the service is stopped.

It is run as a file by the Python below the environment (see ``windows.py``) and imports nothing
but the standard library.
"""

from __future__ import annotations

import ctypes
import json
import logging
import logging.handlers
import subprocess
import sys
import threading
import time
from typing import Any

KEY = r"SYSTEM\CurrentControlSet\Services\{}\Parameters"
AGAIN = 3.0
"""Seconds until Modora is started again after it ended."""
LOG_SIZE, LOG_FILES = 10 * 1024 * 1024, 5

OWN_PROCESS = 0x10
STOPPED, START_PENDING, STOP_PENDING, RUNNING = 1, 2, 3, 4
ACCEPT_STOP_AND_SHUTDOWN = 0x1 | 0x4
CONTROL_STOP, CONTROL_INTERROGATE, CONTROL_SHUTDOWN = 1, 4, 5
CTRL_C_EVENT = 0


class Keeper:
    """Runs a command until :meth:`stop`."""

    def __init__(self, parameters: dict[str, Any], environment: dict[str, str]) -> None:
        self.parameters = parameters
        self.environment = {**environment, **parameters["environment"], "PYTHONUTF8": "1"}
        self.stopping = threading.Event()
        self.child: subprocess.Popen[bytes] | None = None
        handler = logging.handlers.RotatingFileHandler(
            parameters["log"], maxBytes=LOG_SIZE, backupCount=LOG_FILES, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter("%(message)s"))
        self.log = logging.Logger("modora-service")
        self.log.addHandler(handler)

    def run(self) -> None:
        while not self.stopping.is_set():
            try:
                self.child = subprocess.Popen(
                    self.parameters["command"], cwd=self.parameters["directory"],
                    env=self.environment, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                )  # fmt: skip
            except OSError as exc:
                self.log.error("cannot start %s: %s", self.parameters["command"], exc)
            else:
                assert self.child.stdout is not None
                for line in self.child.stdout:
                    self.log.info(line.decode("utf-8", "replace").rstrip())
                code = self.child.wait()
                if not self.stopping.is_set():
                    self.log.error("modora ended with status %s, starting it again", code)
            self.stopping.wait(AGAIN)

    def stop(self) -> None:
        """Ctrl+C for everything on this console; what is left after a while is ended."""
        self.stopping.set()
        child = self.child
        if child is None or child.poll() is not None:
            return
        _windll().kernel32.GenerateConsoleCtrlEvent(CTRL_C_EVENT, 0)
        try:
            child.wait(self.parameters["stop_seconds"])
        except subprocess.TimeoutExpired:
            self.log.error("modora does not stop, ending it")
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(child.pid)], capture_output=True)


def _windll() -> Any:
    return getattr(ctypes, "windll")  # noqa: B009 (other systems have none)


def _end_together(kernel: Any) -> None:
    """Everything started from here ends with this process, however that ends: a Modora left
    behind would keep the port from the next one."""
    if sys.platform != "win32":
        return
    from ctypes import wintypes

    limits = (ctypes.c_byte * (144 if ctypes.sizeof(ctypes.c_void_p) == 8 else 112))()
    ctypes.c_uint32.from_buffer(limits, 16).value = 0x2000  # LimitFlags: KILL_ON_JOB_CLOSE
    kernel.CreateJobObjectW.restype = kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
    ]  # fmt: skip
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job = kernel.CreateJobObjectW(None, None)  # its handle stays open as long as the process
    extended = 9  # JobObjectExtendedLimitInformation
    kernel.SetInformationJobObject(job, extended, limits, ctypes.sizeof(limits))
    kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())


def serve(name: str) -> None:
    """Be the service ``name`` until Windows stops it."""
    if sys.platform != "win32":
        raise SystemExit("this is for Windows")
    import os
    import winreg
    from ctypes import wintypes

    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, KEY.format(name)) as key:
        parameters = json.loads(winreg.QueryValueEx(key, "Modora")[0])
    kernel, api = ctypes.WinDLL("kernel32"), ctypes.WinDLL("advapi32", use_last_error=True)

    class Status(ctypes.Structure):
        _fields_ = [(field, wintypes.DWORD) for field in (
            "type", "state", "accepted", "exit_code", "own_exit_code", "check_point", "wait_hint")]  # fmt: skip

    Handler = ctypes.WINFUNCTYPE(
        wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p
    )
    Main = ctypes.WINFUNCTYPE(None, wintypes.DWORD, ctypes.POINTER(wintypes.LPWSTR))

    class Entry(ctypes.Structure):
        _fields_ = [("name", wintypes.LPWSTR), ("main", Main)]

    api.RegisterServiceCtrlHandlerExW.restype = wintypes.HANDLE
    api.RegisterServiceCtrlHandlerExW.argtypes = [wintypes.LPCWSTR, Handler, ctypes.c_void_p]
    api.SetServiceStatus.argtypes = [wintypes.HANDLE, ctypes.POINTER(Status)]

    # Modora is stopped with Ctrl+C, which needs a console, and which is not for this process
    kernel.AllocConsole()
    Console = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
    ignore = Console(lambda event: True)
    kernel.SetConsoleCtrlHandler(ignore, True)

    _end_together(kernel)
    keeper = Keeper(parameters, dict(os.environ))
    handle: Any = None

    def tell(state: int, wait: float = 0) -> None:
        accepted = ACCEPT_STOP_AND_SHUTDOWN if state == RUNNING else 0
        status = Status(OWN_PROCESS, state, accepted, 0, 0, 0, int(wait * 1000))
        api.SetServiceStatus(handle, ctypes.byref(status))

    def control(code: int, _type: int, _data: Any, _context: Any) -> int:
        if code in (CONTROL_STOP, CONTROL_SHUTDOWN):
            tell(STOP_PENDING, parameters["stop_seconds"] + 10)
            threading.Thread(target=keeper.stop, daemon=True).start()
            return 0
        return 0 if code == CONTROL_INTERROGATE else 120  # ERROR_CALL_NOT_IMPLEMENTED

    on_control = Handler(control)

    def main(_count: int, _arguments: Any) -> None:
        nonlocal handle
        handle = api.RegisterServiceCtrlHandlerExW(name, on_control, None)
        tell(RUNNING)
        try:
            keeper.run()
        finally:
            time.sleep(0.1)
            tell(STOPPED)

    on_main = Main(main)
    table = (Entry * 2)(Entry(name, on_main), Entry(None, Main()))
    if not api.StartServiceCtrlDispatcherW(table):
        raise SystemExit(f"Windows starts this, nobody else: error {ctypes.get_last_error()}")


if __name__ == "__main__":
    serve(sys.argv[1])
