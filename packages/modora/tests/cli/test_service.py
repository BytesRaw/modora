# SPDX-License-Identifier: Apache-2.0
"""P25.4: what `modora service` writes for each system, and what it refuses. That the services
really run is checked by tools/service_check.py, in CI on Linux, macOS and Windows."""

import json
import os
import plistlib
import sys
from pathlib import Path

import pytest

from modora import service
from modora.cli.service import units
from modora.config import Config
from modora.service import MARK, ServiceError, State, Unit, unit_names, windows
from modora.service.launchd import Launchd
from modora.service.systemd import Systemd
from modora.service.windows import WindowsServices

posix = pytest.mark.skipif(sys.platform == "win32", reason="paths and accounts of POSIX")


@pytest.fixture
def unit(tmp_path):
    return Unit(name="modora-acme", description="Modora (acme): web server",
                arguments=("run", "--no-build"), config=tmp_path / "acme 100%.conf",
                directory=tmp_path, user="modora", python="/opt/ac me/$bin/python",
                writes=(tmp_path,))  # fmt: skip


@pytest.fixture
def config(tmp_path):
    def make(**options):
        file = tmp_path / "modora.conf"
        options = {"db_url": "postgresql://localhost/acme", "data_dir": str(tmp_path / "data"),
                   **options}  # fmt: skip
        lines = [f"{key} = {value}" for key, value in options.items()]
        file.write_text("\n".join(["[modora]", *lines]), encoding="utf-8")
        return Config.load(file=file, environ={})

    return make


def test_names():
    assert unit_names(None) == ("modora", "modora-jobs")
    assert unit_names("acme") == ("modora-acme", "modora-acme-jobs")
    for wrong in ("Acme", "a b", "-a", "a/b", "x" * 41, "jobs", "acme-jobs"):
        with pytest.raises(ServiceError):
            unit_names(wrong)


def test_an_installation_has_a_server_and_job_workers(config, tmp_path):
    web, jobs = units(config(), None, None, "someone")
    assert web.command[1:] == ["-P", "-m", "modora", "run", "--no-build"]
    assert jobs.command[1:] == ["-P", "-m", "modora", "jobs", "--concurrency", "2"]
    assert web.config == tmp_path / "modora.conf"
    assert (web.directory, web.writes) == (tmp_path / "data", (tmp_path / "data",))
    assert len(units(config(job_workers=2), None, None, None)) == 1  # threads of the server
    assert units(config(job_workers=2), None, 4, None)[1].arguments[-1] == "4"
    assert len(units(config(), None, 0, None)) == 1
    assert units(config(stop_delay=5), None, None, None)[0].stop_seconds == 45


def test_relative_paths_start_where_it_was_installed(config, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "x.db").touch()
    web, _ = units(config(db_url="sqlite:///x.db", data_dir="files"), None, None, None)
    assert web.directory == tmp_path
    assert web.writes == (tmp_path / "files", tmp_path)
    assert web.files == (tmp_path / "x.db",)


def test_the_folder_of_backups_is_made_too(config, tmp_path):
    web, _ = units(config(backup_to=str(tmp_path / "safe")), None, None, None)
    assert web.writes == (tmp_path / "data", tmp_path / "safe")
    assert web.directory == tmp_path / "data"
    assert units(config(backup_to="s3://safe"), None, None, None)[0].writes == (tmp_path / "data",)


def test_a_configuration_file_is_needed(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ServiceError, match="configuration file"):
        units(Config.load(environ={}), None, None, None)


# ---------------------------------------------------------------- what is written


def test_systemd(unit, tmp_path):
    text = Systemd(system=True, folder=tmp_path).content(unit)
    lines = text.splitlines()
    assert lines[0] == f"# {MARK}"
    assert "User=modora" in lines
    assert r'ExecStart="/opt/ac me/$$bin/python" -P -m modora run --no-build' in lines
    assert any(x.startswith('Environment="MODORA_CONFIG=') and "100%%.conf" in x for x in lines)
    for line in ("Restart=always", "KillMode=mixed", "TimeoutStopSec=40", "NoNewPrivileges=true",
                 "WantedBy=multi-user.target", "StartLimitIntervalSec=0"):  # fmt: skip
        assert line in lines
    own = Systemd(system=False, folder=tmp_path).content(unit)
    assert "User=" not in own
    assert "WantedBy=default.target" in own


def test_launchd(unit, tmp_path):
    text = Launchd(system=True, folder=tmp_path, logs=tmp_path).content(unit)
    assert MARK in text
    job = plistlib.loads(text.encode())
    assert job["ProgramArguments"] == unit.command
    assert job["EnvironmentVariables"] == {"MODORA_CONFIG": str(unit.config)}
    assert (job["Label"], job["UserName"]) == ("modora-acme", "modora")
    assert job["KeepAlive"] is job["RunAtLoad"] is True
    assert job["StandardErrorPath"] == str(tmp_path / "modora-acme.log")
    own = Launchd(system=False, folder=tmp_path, logs=tmp_path).content(unit)
    assert "UserName" not in plistlib.loads(own.encode())


def test_windows(unit, tmp_path):
    system = WindowsServices()
    create = system._create(unit)
    assert create[create.index("obj=") + 1] == r"NT SERVICE\modora-acme"
    assert create[create.index("start=") + 1] == "delayed-auto"
    program = create[create.index("binPath=") + 1]
    assert program.endswith("modora-acme")
    assert str(windows.HOST) in program
    grants = {command[1]: command[3] for command in system._icacls(unit)}
    assert grants[str(tmp_path)].endswith(":(OI)(CI)M")
    assert grants[str(unit.config)].endswith(r"modora-acme:R")
    text = system.text(unit)
    written = json.loads(text[text.index("{") :])
    assert written["command"] == unit.command
    assert written["log"] == str(tmp_path / "logs" / "modora-acme.log")


# ---------------------------------------------------------------- what is refused


def test_a_file_of_somebody_else_is_left_alone(unit, tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr("modora.service.systemd.call", lambda *a, **k: called.append(a))
    monkeypatch.setattr("modora.service.systemd.prepare", lambda unit: None)
    system = Systemd(system=True, folder=tmp_path)
    path = tmp_path / "modora-acme.service"
    path.write_text("[Service]\nExecStart=/mine\n", encoding="utf-8")
    with pytest.raises(ServiceError, match="was not written by modora"):
        system.install(unit)
    with pytest.raises(ServiceError, match="was not written by modora"):
        system.uninstall(unit.name)
    assert path.read_text(encoding="utf-8") == "[Service]\nExecStart=/mine\n"
    assert not called
    path.unlink()
    system.install(unit)
    system.install(unit)  # a new version of our own
    assert MARK in path.read_text(encoding="utf-8")


@posix
def test_services_do_not_run_as_root(monkeypatch):
    for system in (Systemd(system=True), Launchd(system=True)):
        with pytest.raises(ServiceError, match="root"):
            system.account("root")
        with pytest.raises(ServiceError, match="no account"):
            system.account("nobody-of-this-name")
    for system in (Systemd(system=False), Launchd(system=False)):
        assert system.account(None) is None
        with pytest.raises(ServiceError, match="only root"):
            system.account("daemon")
    monkeypatch.delenv("SUDO_USER", raising=False)
    with pytest.raises(ServiceError, match="--run-as"):
        Launchd(system=True).account(None)


@posix
def test_what_the_account_cannot_use_is_told_before(config, tmp_path):
    from dataclasses import replace

    from modora.service.posix import prepare

    (web, _) = units(config(), None, None, None)
    prepare(web)
    assert (tmp_path / "data").is_dir()  # it was missing
    with pytest.raises(ServiceError, match="cannot read /nowhere"):
        prepare(replace(web, reads=(Path("/nowhere"),)))
    with pytest.raises(ServiceError, match="cannot run"):
        prepare(replace(web, python="/nowhere/python"))
    web.config.write_text("[modora]\nworkers = many\n", encoding="utf-8")
    with pytest.raises(ServiceError, match="workers"):
        prepare(web)
    if os.geteuid() == 0:  # type: ignore[attr-defined]
        with pytest.raises(ServiceError, match="nobody cannot"):
            prepare(replace(web, user="nobody"))


# ---------------------------------------------------------------- the commands


class Fake(service.Manager):
    def __init__(self):
        self.did, self.states = [], {}

    def text(self, unit):
        return f"text of {unit.name}"

    def account(self, wanted):
        self.did.append(("account", wanted))
        return wanted or "modora"

    def account_name(self, wanted):
        return wanted or "modora"

    def install(self, unit):
        self.did.append(("install", unit.name, unit.user))
        self.states.setdefault(unit.name, State(True, at_boot=True))

    def uninstall(self, name):
        self.did.append(("uninstall", name))
        del self.states[name]

    def start(self, name):
        self.did.append(("start", name))
        self.states[name] = State(True, True, 7, True)

    def stop(self, name):
        self.did.append(("stop", name))
        self.states[name] = State(True, at_boot=True)

    def state(self, name):
        return self.states.get(name, State(False))

    def logs(self, names, lines, follow):
        self.did.append(("logs", tuple(names), lines, follow))


@pytest.fixture
def fake(monkeypatch):
    fake = Fake()
    monkeypatch.setattr(service, "manager", lambda: fake)
    return fake


@pytest.fixture
def said(cli):
    """Run a command that ends with ``code``; returns what it printed."""

    def run(*arguments, code=0):
        result = cli(*arguments, ok=False)
        assert result.exit_code == code, result.output
        return result.output

    return run


def test_commands(said, fake, config):
    conf = str(config().file)
    assert "not installed" in said("service", "status", code=3)
    assert "is not installed" in said("service", "start", code=1)
    shown = said("-c", conf, "service", "install", "--print")
    assert "text of modora\ntext of modora-jobs" in shown
    assert fake.did == []  # nothing was changed
    said("-c", conf, "service", "install", "--run-as", "someone")
    assert ("install", "modora-jobs", "someone") in fake.did
    shown = said("service", "status")
    assert "modora: running (process 7)" in shown
    said("service", "stop")
    assert "modora-jobs: not running" in said("service", "status", code=3)
    said("service", "restart")
    said("service", "logs", "-n", "5")
    assert fake.did[-1] == ("logs", ("modora", "modora-jobs"), 5, False)
    said("-c", conf, "service", "install", "--jobs", "0")
    assert list(fake.states) == ["modora"]  # the job workers are not needed any more
    said("service", "uninstall")
    assert not fake.states


def test_settings_of_the_environment_are_named(said, fake, config, monkeypatch):
    monkeypatch.setenv("MODORA_WORKERS", "3")
    shown = said("-c", str(config().file), "service", "install", "--print")
    assert "not part of the services" in shown
    assert "MODORA_WORKERS" in shown


def test_the_end_of_logs(tmp_path, capsys):
    one, two = tmp_path / "one.log", tmp_path / "two.log"
    one.write_text("".join(f"line {n}\n" for n in range(500)), encoding="utf-8")
    service.tail([one, two], 2, follow=False)  # the second does not exist yet
    assert capsys.readouterr().out == "line 498\nline 499\n"


def test_python_m_modora():
    import subprocess

    done = subprocess.run([sys.executable, "-P", "-m", "modora", "--version"],
                          capture_output=True, text=True)  # fmt: skip
    assert done.stdout.startswith("modora ")
