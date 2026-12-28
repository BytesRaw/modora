# SPDX-License-Identifier: Apache-2.0
"""``modora service``: the web server and the job workers as services of the operating system.

A :class:`Unit` says what has to run; a :class:`Manager` for systemd (Linux), launchd (macOS) or
the Windows service manager writes it down, starts it and tells its state. Services start with
the machine, are started again when they fail, and run as an account without special rights.
"""

from __future__ import annotations

import re
import subprocess
import sys
import time
from abc import ABC, abstractmethod
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

__all__ = ["MARK", "Manager", "ServiceError", "State", "Unit", "manager", "unit_names"]

MARK = "Written by `modora service install`; run it again to change it."
"""In every file written: files without it are somebody's own and are left alone."""


class ServiceError(Exception):
    """A service cannot be installed or controlled; the message says what to do."""


@dataclass(frozen=True)
class Unit:
    """One service."""

    name: str
    description: str
    arguments: tuple[str, ...]
    """Of ``modora``: ``("run",)``."""
    config: Path
    directory: Path
    """Where it runs: what relative paths of the configuration start from."""
    user: str | None = None
    """The account it runs as (``None``: the one of the person who installs it)."""
    stop_seconds: int = 40
    """How long it may take to finish requests and jobs before it is ended."""
    reads: tuple[Path, ...] = ()
    """Folders and files it has to read, besides its program and configuration."""
    writes: tuple[Path, ...] = ()
    """Folders it writes to."""
    files: tuple[Path, ...] = ()
    """Files that exist already and that it has to change."""
    python: str = field(default_factory=lambda: sys.executable)

    @property
    def command(self) -> list[str]:
        # -P: a module next to the data is not imported in place of the real one
        return [self.python, "-P", "-m", "modora", *self.arguments]


@dataclass(frozen=True)
class State:
    """What the system says of a service."""

    installed: bool
    running: bool = False
    pid: int | None = None
    at_boot: bool = False


def unit_names(name: str | None) -> tuple[str, str]:
    """The names of the web server and of the job workers of an installation."""
    if not name:
        return "modora", "modora-jobs"
    if not re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?", name):
        raise ServiceError(f"invalid name {name!r}: use small letters, digits and hyphens")
    if name == "jobs" or name.endswith("-jobs"):
        raise ServiceError(f"{name!r} could be the job workers of another installation")
    return f"modora-{name}", f"modora-{name}-jobs"


class Manager(ABC):
    """Services of one operating system."""

    @abstractmethod
    def text(self, unit: Unit) -> str:
        """What :meth:`install` does, for people to read (``--print``). Changes nothing."""

    @abstractmethod
    def account(self, wanted: str | None) -> str | None:
        """The account services run as; made if it is ours to make. Raises when it is none that
        services should have."""

    @abstractmethod
    def account_name(self, wanted: str | None) -> str | None:
        """Like :meth:`account`, without looking or making it."""

    @abstractmethod
    def install(self, unit: Unit) -> None:
        """Write the service down, or its new version, to be started with the machine."""

    @abstractmethod
    def uninstall(self, name: str) -> None:
        """Stop and remove it."""

    @abstractmethod
    def start(self, name: str) -> None: ...

    @abstractmethod
    def stop(self, name: str) -> None: ...

    def restart(self, name: str) -> None:
        self.stop(name)
        self.start(name)

    @abstractmethod
    def state(self, name: str) -> State: ...

    @abstractmethod
    def logs(self, names: Sequence[str], lines: int, follow: bool) -> None:
        """Print the last lines services logged, and go on when ``follow``."""


def manager() -> Manager:
    """The service manager of this system."""
    if sys.platform == "win32":
        from modora.service.windows import WindowsServices

        return WindowsServices()
    if sys.platform == "darwin":
        from modora.service.launchd import Launchd

        return Launchd()
    if sys.platform.startswith("linux"):
        from modora.service.systemd import Systemd

        return Systemd()
    raise ServiceError(f"no services on {sys.platform}: run `modora run` with its own tools")


def call(command: Sequence[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    """Run a tool of the system; with ``check``, its failure is a :class:`ServiceError`."""
    try:
        done = subprocess.run(command, capture_output=True, text=True, errors="replace")
    except FileNotFoundError:
        raise ServiceError(f"{command[0]} was not found on this system") from None
    if check and done.returncode:
        said = done.stderr.strip() or done.stdout.strip() or f"status {done.returncode}"
        raise ServiceError(f"{' '.join(command[:3])}: {said}")
    return done


def is_ours(path: Path) -> bool:
    """Whether a file was written by us (or does not exist)."""
    return not path.exists() or MARK in path.read_text(encoding="utf-8", errors="replace")


def write(path: Path, content: str) -> None:
    if not is_ours(path):
        raise ServiceError(f"{path} was not written by modora: remove it, or choose a --name")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def tail(paths: Iterable[Path], lines: int, follow: bool) -> None:
    """Print the end of log files, and what is added when ``follow``."""
    places: dict[Path, int] = {}
    several = len(list(paths := [path for path in paths if path.exists()])) > 1
    for path in paths:
        if several:
            print(f"==> {path} <==")
        with path.open("rb") as file:
            size = file.seek(0, 2)
            file.seek(max(0, size - 400 * max(lines, 1)))
            found = file.read().decode("utf-8", "replace").splitlines()
            places[path] = file.tell()
        print("\n".join(found[-lines:] if lines else []))
    while follow:
        time.sleep(0.5)
        for path, place in places.items():
            if not path.exists():
                continue
            if path.stat().st_size < place:  # begun anew
                place = 0
            with path.open("rb") as file:
                file.seek(place)
                added = file.read()
                places[path] = file.tell()
            if added:
                print(added.decode("utf-8", "replace"), end="", flush=True)
