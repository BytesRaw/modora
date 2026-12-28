# SPDX-License-Identifier: Apache-2.0
"""``modora service``: install, control and look at the services of this installation."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer

if TYPE_CHECKING:
    from modora.config import Config
    from modora.service import Unit

service_app = typer.Typer(
    help="The web server and the job workers as services of the system.", no_args_is_help=True
)

NameOption = Annotated[
    str | None,
    typer.Option("--name", help="Tells several installations on one machine apart."),
]
JOB_THREADS = 2


def _fail(message: object) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(1)


def units(config: Config, name: str | None, jobs: int | None, user: str | None) -> list[Unit]:
    """The services an installation needs: the web server, and the job workers unless the web
    server runs them in threads."""
    from sqlalchemy.engine import make_url

    from modora.service import ServiceError, Unit, unit_names

    if config.file is None:
        raise ServiceError(
            "a service needs a configuration file: `modora -c /etc/modora/modora.conf service "
            "install`, or a modora.conf in this folder"
        )
    here = Path.cwd()
    data = Path(os.path.abspath(config.data_dir))
    writes = [data]
    backups = "" if config.backup_to.startswith("s3://") else config.backup_to
    if backups:
        writes.append(Path(os.path.abspath(backups)))
    url = make_url(config.db_url)
    files: list[Path] = []
    if url.get_backend_name() == "sqlite" and url.database:
        file = Path(os.path.abspath(url.database))
        writes.append(file.parent)
        files += [file] if file.exists() else []
    relative = (
        not Path(config.data_dir).is_absolute()
        or (bool(backups) and not Path(backups).is_absolute())
        or (url.get_backend_name() == "sqlite" and not Path(url.database or "/").is_absolute())
    )
    web, workers = unit_names(name)
    if jobs is None:
        jobs = 0 if config.job_workers else JOB_THREADS
    shared = {
        "config": Path(os.path.abspath(config.file)),
        "directory": here if relative else data,
        "user": user,
        "stop_seconds": 40 + int(config.stop_delay),
        "reads": tuple(Path(os.path.abspath(path)) for path in config.addons_path),
        "writes": tuple(dict.fromkeys(writes)),
        "files": tuple(files),
    }
    label = f"Modora ({name})" if name else "Modora"
    found = [Unit(name=web, description=f"{label}: web server",
                  arguments=("run", "--no-build"), **shared)]  # fmt: skip
    if jobs:
        found.append(Unit(name=workers, description=f"{label}: jobs",
                          arguments=("jobs", "--concurrency", str(jobs)), **shared))  # fmt: skip
    return found


@service_app.command("install")
def service_install(
    ctx: typer.Context,
    name: NameOption = None,
    jobs: Annotated[
        int | None,
        typer.Option(
            "--jobs", min=0, help="Job worker threads (default 2, or none with job_workers set)."
        ),
    ] = None,
    run_as: Annotated[
        str | None,
        typer.Option("--run-as", help="Account of the services (Linux: modora, made if needed)."),
    ] = None,
    print_only: Annotated[
        bool, typer.Option("--print", help="Show what would be installed, change nothing.")
    ] = False,
    start: Annotated[bool, typer.Option("--start/--no-start", help="Start them now.")] = True,
) -> None:
    """Install the services, or their new version, and start them. They start with the machine
    and again after a failure. With sudo they belong to the system, else to you."""
    from modora.cli.main import load_config
    from modora.service import ServiceError, manager, unit_names

    config = load_config(ctx)
    left_out = sorted(
        key for key in os.environ if key.startswith("MODORA_") and key != "MODORA_CONFIG"
    )
    if left_out:
        typer.echo(f"not part of the services, put them in {config.file or 'the configuration'}: "
                   f"{', '.join(left_out)}", err=True)  # fmt: skip
    try:
        system = manager()
        if print_only:
            wanted = units(config, name, jobs, system.account_name(run_as))
            typer.echo("\n".join(system.text(unit) for unit in wanted))
            return
        units(config, name, jobs, None)  # what is wrong with it, before an account is made
        wanted = units(config, name, jobs, system.account(run_as))
        for unit in wanted:
            system.install(unit)
        kept = {unit.name for unit in wanted}
        for other in unit_names(name):
            if other not in kept and system.state(other).installed:
                system.uninstall(other)
        for unit in wanted:
            if start:
                system.restart(unit.name)
            typer.echo(f"{unit.name} {'installed and started' if start else 'installed'}")
    except PermissionError as exc:
        raise _fail(f"{exc.strerror}: {exc.filename} (use sudo)") from None
    except ServiceError as exc:
        raise _fail(exc) from None


def _installed(name: str | None) -> tuple[object, list[str]]:
    from modora.service import ServiceError, manager, unit_names

    system = manager()
    found = [unit for unit in unit_names(name) if system.state(unit).installed]
    if not found:
        raise ServiceError(f"{unit_names(name)[0]} is not installed (`modora service install`)")
    return system, found


def _each(name: str | None, action: str, said: str) -> None:
    from modora.service import ServiceError

    try:
        system, found = _installed(name)
        for unit in found:
            getattr(system, action)(unit)
            typer.echo(f"{unit} {said}")
    except PermissionError as exc:
        raise _fail(f"{exc.strerror}: {exc.filename} (use sudo)") from None
    except ServiceError as exc:
        raise _fail(exc) from None


@service_app.command("uninstall")
def service_uninstall(name: NameOption = None) -> None:
    """Stop and remove the services. Configuration, data and account stay."""
    _each(name, "uninstall", "removed")


@service_app.command("start")
def service_start(name: NameOption = None) -> None:
    """Start the services."""
    _each(name, "start", "started")


@service_app.command("stop")
def service_stop(name: NameOption = None) -> None:
    """Stop the services until they are started again, or the machine is."""
    _each(name, "stop", "stopped")


@service_app.command("restart")
def service_restart(name: NameOption = None) -> None:
    """Stop and start the services, for instance after a change of the configuration."""
    _each(name, "restart", "restarted")


@service_app.command("status")
def service_status(name: NameOption = None) -> None:
    """Show whether the services run (exit status 3 when one does not)."""
    from modora.service import ServiceError, manager, unit_names

    try:
        system = manager()
        states = {unit: system.state(unit) for unit in unit_names(name)}
    except ServiceError as exc:
        raise _fail(exc) from None
    shown = {unit: state for unit, state in states.items() if state.installed}
    if not shown:
        typer.echo(f"{unit_names(name)[0]} is not installed")
        raise typer.Exit(3)
    for unit, state in shown.items():
        run = f"running (process {state.pid})" if state.running else "not running"
        typer.echo(f"{unit}: {run}{'' if state.at_boot else ', not started with the machine'}")
    if not all(state.running for state in shown.values()):
        raise typer.Exit(3)


@service_app.command("logs")
def service_logs(
    name: NameOption = None,
    lines: Annotated[int, typer.Option("--lines", "-n", min=0, help="Of the past.")] = 100,
    follow: Annotated[bool, typer.Option("--follow", "-f", help="Go on until Ctrl+C.")] = False,
) -> None:
    """Show what the services logged."""
    from modora.service import Manager, ServiceError

    try:
        system, found = _installed(name)
        assert isinstance(system, Manager)
        system.logs(found, lines, follow)
    except ServiceError as exc:
        raise _fail(exc) from None
    except KeyboardInterrupt:
        pass
