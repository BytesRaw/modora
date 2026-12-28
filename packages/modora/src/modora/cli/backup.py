# SPDX-License-Identifier: Apache-2.0
"""``modora backup``: make, schedule, list, check and restore backups of a database."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Any

import typer

backup_app = typer.Typer(help="Back up databases with their files.", no_args_is_help=True)

DbOption = Annotated[
    str | None,
    typer.Option("--db", "-d", help="Database URL, or a name on the configured server."),
]
AddonsPathOption = Annotated[
    list[str] | None, typer.Option("--addons-path", help="Extra addons folder (repeatable).")
]
BackupArgument = Annotated[
    str | None, typer.Argument(help="Its name as `modora backup list` shows it (default: newest).")
]


@contextmanager
def _open(ctx: typer.Context, db: str | None, addons_path: list[str] | None) -> Iterator[Any]:
    """The loader of the database; errors end the command with a message."""
    from modora.cli.main import (
        _command_setup,
        _database_url,
        _errors,
        _loader,
        _require_database,
    )

    config = _command_setup(ctx, addons_path=addons_path)
    url = _database_url(config, db)
    with _errors():
        _require_database(url)
        yield _loader(ctx, config, url)


@backup_app.command("now")
def backup_now(
    ctx: typer.Context,
    scheduled: Annotated[
        bool, typer.Option("--scheduled", help="Count it as one of the schedule: old ones go.")
    ] = False,
    db: DbOption = None,
    addons_path: AddonsPathOption = None,
) -> None:
    """Make a backup now. It stays until somebody removes it."""
    from modora.orm import SUPERUSER_ID, Environment

    with _open(ctx, db, addons_path) as loader:
        cr = loader.registry().cursor()
        cr.releasable = True  # no transaction is open while the backup is made
        try:
            row = Environment(cr, SUPERUSER_ID, {}, su=True)["sys.backup"]._run(scheduled=scheduled)
            state, error, name = row.state, row.error, row.name
            said = f"{name} ({row.size_mb:g} MB) in {row.place}"
            cr.commit()
        finally:
            cr.close()
    if state != "done":
        typer.echo(f"error: the backup failed: {error}", err=True)
        raise typer.Exit(1)
    typer.echo(said)


@backup_app.command("schedule")
def backup_schedule(
    ctx: typer.Context,
    interval: Annotated[
        str | None, typer.Argument(help="daily, weekly or never (default: show it).")
    ] = None,
    at: Annotated[int | None, typer.Option("--at", min=0, max=23, help="Hour of the day.")] = None,
    tz: Annotated[str | None, typer.Option("--tz", help="Its time zone (Europe/Paris).")] = None,
    keep: Annotated[int | None, typer.Option("--keep", min=1, help="How many to keep.")] = None,
    db: DbOption = None,
    addons_path: AddonsPathOption = None,
) -> None:
    """Say when a database is backed up. Job workers do it (`modora jobs`, `modora service`)."""
    from zoneinfo import ZoneInfo

    if interval not in (None, "daily", "weekly", "never"):
        typer.echo(f"error: {interval!r} is not daily, weekly or never", err=True)
        raise typer.Exit(1)
    with _open(ctx, db, addons_path) as loader:
        if tz is not None:
            try:
                ZoneInfo(tz)
            except (KeyError, ValueError):
                raise ValueError(f"unknown time zone {tz!r}") from None
        with loader.registry().environment() as env:
            for name, value in (("interval", interval), ("hour", at), ("tz", tz), ("keep", keep)):
                if value is not None:
                    env["sys.config"].set_param(f"backup.{name}", str(value))
            now = env["sys.backup"]._schedule()
            due = env["sys.backup"]._next_backup()
    if due is None:
        typer.echo("no scheduled backups")
        return
    typer.echo(f"{now['interval']} at {int(now['hour']):02}:00 ({now['tz']}), the last "
               f"{now['keep']} are kept; next: {due:%Y-%m-%d %H:%M} UTC")  # fmt: skip


@backup_app.command("list")
def backup_list(
    ctx: typer.Context, db: DbOption = None, addons_path: AddonsPathOption = None
) -> None:
    """List the backups there are, the newest first."""
    from modora import backup

    with _open(ctx, db, addons_path) as loader:
        found = backup.files(loader)
        place = backup.place_of(loader.storage, loader.database)
    if not found:
        typer.echo(f"no backups in {place}")
        return
    typer.echo(f"in {place}:")
    for file in found:
        typer.echo(f"{file.name}  {file.date:%Y-%m-%d %H:%M} UTC  {file.size / 1_000_000:,.1f} MB")


@backup_app.command("verify")
def backup_verify(
    ctx: typer.Context,
    name: BackupArgument = None,
    db: DbOption = None,
    addons_path: AddonsPathOption = None,
) -> None:
    """Restore a backup into a scratch database and compare every row and file with it."""
    from modora import backup

    with _open(ctx, db, addons_path) as loader:
        report = backup.verify(loader, name)
        with loader.registry().environment() as env:
            env["sys.backup"]._checked(report)
    for problem in report.problems:
        typer.echo(f"error: {problem}", err=True)
    typer.echo(f"{report.name}: {report.tables} tables, {report.rows} rows and {report.files} files "
               f"{'restored and equal' if report.ok else 'compared'}")  # fmt: skip
    if not report.ok:
        raise typer.Exit(1)


@backup_app.command("restore")
def backup_restore(
    ctx: typer.Context,
    target: Annotated[str, typer.Argument(help="Name or URL of the new database.")],
    name: BackupArgument = None,
    db: DbOption = None,
    addons_path: AddonsPathOption = None,
) -> None:
    """Restore a backup of a database into a new one."""
    from modora import backup
    from modora.cli.main import _command_setup, _database_url, _errors, _loader
    from modora.db.manage import create_database, database_exists
    from modora.modules.archive import load

    config = _command_setup(ctx, addons_path=addons_path)
    with _errors():
        source = _loader(ctx, config, _database_url(config, db))
        url = _database_url(config, target)
        with backup.fetch(source, name) as (found, path):
            if not database_exists(url):
                create_database(url)
            copy = _loader(ctx, config, url)
            load(copy, path)
    typer.echo(f"{found} restored into {copy.database.name}")
