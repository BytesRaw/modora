# SPDX-License-Identifier: Apache-2.0
"""Whether `modora service` works on this machine (PLAN P25.4): installs the services for real,
sees that they serve and run jobs without special rights, ends one the hard way, restarts and
removes them. CI runs it on Linux, macOS and Windows.

  sudo <environment>/bin/python tools/service_check.py <empty folder> [--run-as account]

Run it with the Python of an environment with Modora installed that every account may read, as
root or administrator. It takes about a minute, and removes the services again when it fails.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

NAME = "check"
WEB, JOBS = f"modora-{NAME}", f"modora-{NAME}-jobs"


class Check:
    def __init__(self, folder: Path, port: int, run_as: str | None) -> None:
        self.data = folder / "data"
        self.config = folder / "modora.conf"
        self.database = self.data / "check.db"
        self.port, self.run_as = port, run_as
        self.data.mkdir(parents=True)
        folder.chmod(0o755)
        self.config.write_text(
            f"[modora]\ndb_url = sqlite:///{self.database.as_posix()}\n"
            f"data_dir = {self.data}\nhttp_port = {port}\n", encoding="utf-8",
        )  # fmt: skip

    def modora(self, *arguments: str, code: int = 0) -> str:
        command = [sys.executable, "-P", "-m", "modora", "-c", str(self.config), *arguments]
        done = subprocess.run(command, capture_output=True, text=True, errors="replace")
        said = done.stdout + done.stderr
        if done.returncode != code:
            raise AssertionError(f"{arguments} ended with {done.returncode}, not {code}: {said}")
        return said

    def service(self, action: str, *arguments: str, code: int = 0) -> str:
        said = self.modora("service", action, "--name", NAME, *arguments, code=code)
        print(f"-- service {action} {' '.join(arguments)}\n{said.rstrip()}", flush=True)
        return said

    def answers(self) -> bool:
        with contextlib.suppress(OSError):
            address = f"http://127.0.0.1:{self.port}/web/health"
            with urllib.request.urlopen(address, timeout=3) as answer:
                return answer.status == 200
        return False

    def process(self, name: str) -> int:
        from modora.service import manager

        return manager().state(name).pid or 0

    def jobs_done(self) -> int:
        with contextlib.closing(sqlite3.connect(self.database, timeout=20)) as database:
            query = "SELECT count(*) FROM sys_job WHERE state = 'done'"
            return int(database.execute(query).fetchone()[0])

    def give(self, account: str) -> None:
        for path in (self.data, *self.data.rglob("*")):
            shutil.chown(path, account)

    # ------------------------------------------------------------ the steps
    def run(self) -> None:
        self.modora("db", "init", "--admin-password", "admin")
        with contextlib.closing(sqlite3.connect(self.database)) as database:
            database.execute("UPDATE sys_cron SET nextcall = '2026-01-01 00:00:00.000000'")
            database.commit()
        account = ["--run-as", self.run_as] if self.run_as else []
        assert WEB in self.service("install", "--print", *account)
        self.service("status", code=3)
        if sys.platform != "win32":
            said = self.service("install", *account, code=1)  # the files are those of root
            assert "cannot write" in said, said
            assert not self.process(WEB)
            self.give(said.split("error: ")[1].split(" cannot")[0])
        self.service("install", *account)
        wait("the server answers", self.answers)
        wait("the scheduled actions run", self.jobs_done)
        said = self.service("status")
        assert WEB in said
        assert JOBS in said
        for name in (WEB, JOBS):
            who = owner(self.process(name))
            print(f"{name} runs as {who}")
            assert who.lower() not in ("root", "0", "nt authority\\system"), who

        before = self.process(WEB)
        end(before)
        wait("another process takes over", lambda: self.process(WEB) not in (0, before))
        wait("the server answers again", self.answers)

        self.service("stop")
        assert not self.answers()
        assert "not running" in self.service("status", code=3)
        self.service("start")
        wait("the server answers after a start", self.answers)
        before = self.process(JOBS)
        self.service("restart")
        wait("the server answers after a restart", self.answers)
        assert self.process(JOBS) not in (0, before)
        assert "modora" in self.service("logs", "--lines", "20")

        self.service("install", "--jobs", "0", *account)  # the new version has no job workers
        wait("the server answers after an update", self.answers)
        assert JOBS not in self.service("status")
        self.service("uninstall")
        assert not self.answers()
        assert "not installed" in self.service("status", code=3)


def wait(what: str, check: Callable[[], object], seconds: float = 60.0) -> None:
    started = time.monotonic()
    while not check():
        if time.monotonic() - started > seconds:
            raise AssertionError(f"not within {seconds:.0f} s: {what}")
        time.sleep(0.2)
    print(f"{what}: {time.monotonic() - started:.1f} s", flush=True)


def owner(pid: int) -> str:
    if sys.platform == "win32":
        command = ["powershell", "-NoProfile", "-Command",
                   f"$o = Invoke-CimMethod -MethodName GetOwner -InputObject "
                   f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}'); "
                   "$o.Domain + '\\' + $o.User"]  # fmt: skip
    else:
        command = ["ps", "-o", "user=", "-p", str(pid)]
    return subprocess.run(command, capture_output=True, text=True).stdout.strip()


def end(pid: int) -> None:
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], check=True)
    else:
        os.kill(pid, 9)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])  # type: ignore[union-attr]
    parser.add_argument("folder", type=Path)
    parser.add_argument("--run-as")
    parser.add_argument("--port", type=int, default=18069)
    options = parser.parse_args()
    check = Check(options.folder.absolute(), options.port, options.run_as)
    try:
        check.run()
    except Exception as exc:
        logs = ""
        with contextlib.suppress(Exception):
            logs = check.modora("service", "logs", "--name", NAME, "--lines", "40")
        with contextlib.suppress(Exception):
            check.service("uninstall")
        print(f"{type(exc).__name__}: {exc}\n{logs}", file=sys.stderr)
        if os.environ.get("GITHUB_ACTIONS"):  # shown with the run, without opening its log
            text = f"{type(exc).__name__}: {exc}\n{logs}"[-3500:]
            text = text.replace("%", "%25").replace("\r", "").replace("\n", "%0A")
            print(f"::error title=services::{text}")
        return 1
    print("the services work")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
