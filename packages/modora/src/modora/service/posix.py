# SPDX-License-Identifier: Apache-2.0
"""What systemd and launchd have in common: accounts, and whether one can use the files."""

from __future__ import annotations

import os
import subprocess
import sys

from modora.service import ServiceError, Unit

CHECK = """
import os, sys
problems = []
config, reads, writes = sys.argv[1], sys.argv[2].split(os.pathsep), sys.argv[3].split(os.pathsep)
for path in [config, *filter(None, reads)]:
    if not os.access(path, os.R_OK | os.X_OK if os.path.isdir(path) else os.R_OK):
        problems.append(f"cannot read {path}")
for path in filter(None, writes):
    if not os.access(path, os.W_OK):
        problems.append(f"cannot write {path}")
if not problems:
    import modora.config
    modora.config.Config.load(file=config)
print("; ".join(problems))
"""


def is_root() -> bool:
    return sys.platform != "win32" and os.geteuid() == 0


def lookup(user: str) -> tuple[int, int] | None:
    """The user and group id of an account."""
    if sys.platform == "win32":
        return None
    import pwd

    try:
        entry = pwd.getpwnam(user)
    except KeyError:
        return None
    return entry.pw_uid, entry.pw_gid


def prepare(unit: Unit) -> None:
    """Make the folders it writes to, and check as its account that it can start: before
    anything is installed, with a message that says what is missing."""
    ids = lookup(unit.user) if unit.user else None
    for path in unit.writes:
        if not path.exists():
            path.mkdir(parents=True, mode=0o750)
            if ids:
                os.chown(path, *ids)  # type: ignore[attr-defined]
    who = unit.user or "this account"
    command = [unit.python, "-P", "-c", CHECK, str(unit.config),
               os.pathsep.join(map(str, (unit.directory, *unit.reads))),
               os.pathsep.join(map(str, (*unit.writes, *unit.files)))]  # fmt: skip
    options = {"user": ids[0], "group": ids[1], "extra_groups": []} if ids else {}
    environ = {k: v for k, v in os.environ.items() if not k.startswith(("MODORA_", "PYTHON"))}
    try:
        done = subprocess.run(command, capture_output=True, text=True, cwd="/", env=environ,
                              **options)  # type: ignore[call-overload]  # fmt: skip
    except OSError:
        raise ServiceError(
            f"{who} cannot run {unit.python}: install Modora outside of home folders, for "
            "instance in /opt (with uv: set UV_PYTHON_INSTALL_DIR=/opt/python), or choose the "
            "account with --run-as"
        ) from None
    said = done.stdout.strip()
    if done.returncode:
        last = (done.stderr.strip().splitlines() or ["it does not start"])[-1]
        said = f"cannot use {unit.python}: {last}"
    if said:
        raise ServiceError(
            f"{who} {said} (give it the files with `chown`, or choose the account with --run-as)"
        )
