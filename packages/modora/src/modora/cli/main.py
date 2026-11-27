# SPDX-License-Identifier: Apache-2.0
"""Command definitions for ``modora``.

Commands that are not implemented yet are registered as stubs so ``--help`` documents the
whole interface. A stub exits with status 2 and names the PLAN task that implements it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

import typer

from modora import __version__
from modora.config import OPTIONS, Config, ConfigError

app = typer.Typer(
    name="modora",
    help="Modora: modular business applications in Python.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_enable=False,
)
module_app = typer.Typer(help="Install, upgrade, uninstall and list modules.", no_args_is_help=True)
db_app = typer.Typer(help="Create, drop, dump, load and duplicate databases.", no_args_is_help=True)
i18n_app = typer.Typer(help="Export and import translations.", no_args_is_help=True)
app.add_typer(module_app, name="module")
app.add_typer(db_app, name="db")
app.add_typer(i18n_app, name="i18n")

DbOption = Annotated[
    str | None, typer.Option("--db", "-d", help="Database URL (overrides config).")
]
AddonsPathOption = Annotated[
    list[str] | None, typer.Option("--addons-path", help="Extra addons folder (repeatable).")
]
ModulesArgument = Annotated[list[str], typer.Argument(help="Module names.")]


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"modora {__version__}")
        raise typer.Exit


@app.callback()
def root(
    ctx: typer.Context,
    config: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="INI config file (default: ./modora.conf)."),
    ] = None,
    version: Annotated[
        bool,
        typer.Option(
            "--version", callback=_version_callback, is_eager=True, help="Show the version."
        ),
    ] = False,
) -> None:
    """Modora: modular business applications in Python."""
    ctx.obj = {"config_file": config}


def load_config(ctx: typer.Context, **cli: Any) -> Config:
    """Resolve the configuration for a command, turning errors into a clean exit."""
    root_obj = ctx.find_root().obj or {}
    try:
        return Config.load(cli, file=root_obj.get("config_file"))
    except ConfigError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from None


def _not_implemented(command: str, task: str) -> None:
    typer.echo(f"`modora {command}` is not implemented yet (PLAN {task}).", err=True)
    raise typer.Exit(2)


# ---------------------------------------------------------------- implemented commands


@app.command("config")
def config_cmd(
    ctx: typer.Context, db: DbOption = None, addons_path: AddonsPathOption = None
) -> None:
    """Print the effective configuration and where each value comes from."""
    config = load_config(ctx, db_url=db, addons_path=addons_path)
    typer.echo(f"# config file: {config.file or '(none)'}")
    width = max(len(option.name) for option in OPTIONS)
    for option in OPTIONS:
        value = config[option.name]
        shown = ",".join(value) if isinstance(value, tuple) else value
        typer.echo(f"{option.name:<{width}} = {shown}    # {config.source(option.name)}")


# ---------------------------------------------------------------- stubs


@app.command()
def shell(ctx: typer.Context, db: DbOption = None, addons_path: AddonsPathOption = None) -> None:
    """Open an interactive Python shell with `env` bound to a database."""
    load_config(ctx, db_url=db, addons_path=addons_path)
    _not_implemented("shell", "P4.6")


@app.command()
def run(
    ctx: typer.Context,
    db: DbOption = None,
    addons_path: AddonsPathOption = None,
    workers: Annotated[int | None, typer.Option(help="HTTP worker processes.")] = None,
    http_port: Annotated[int | None, typer.Option("--port", "-p", help="HTTP port.")] = None,
) -> None:
    """Run the HTTP server."""
    load_config(ctx, db_url=db, addons_path=addons_path, workers=workers, http_port=http_port)
    _not_implemented("run", "P5.1")


@app.command()
def jobs(
    ctx: typer.Context,
    db: DbOption = None,
    concurrency: Annotated[int, typer.Option(help="Parallel job workers.")] = 1,
) -> None:
    """Run job and cron workers."""
    load_config(ctx, db_url=db)
    _not_implemented("jobs", "P7.2")


@app.command("test")
def run_tests(
    ctx: typer.Context,
    db: DbOption = None,
    tags: Annotated[str | None, typer.Option(help="Test tags, e.g. /shop.")] = None,
) -> None:
    """Run module tests against a database."""
    load_config(ctx, db_url=db)
    _not_implemented("test", "P4")


@app.command()
def scaffold(
    name: Annotated[str, typer.Argument(help="Module name.")],
    dest: Annotated[Path, typer.Argument(help="Destination folder.")] = Path("addons"),
) -> None:
    """Create a new module skeleton."""
    _not_implemented("scaffold", "P10.2")


@module_app.command("install")
def module_install(ctx: typer.Context, modules: ModulesArgument, db: DbOption = None) -> None:
    """Install modules."""
    load_config(ctx, db_url=db)
    _not_implemented("module install", "P4.5")


@module_app.command("upgrade")
def module_upgrade(ctx: typer.Context, modules: ModulesArgument, db: DbOption = None) -> None:
    """Upgrade modules."""
    load_config(ctx, db_url=db)
    _not_implemented("module upgrade", "P4.5")


@module_app.command("uninstall")
def module_uninstall(ctx: typer.Context, modules: ModulesArgument, db: DbOption = None) -> None:
    """Uninstall modules."""
    load_config(ctx, db_url=db)
    _not_implemented("module uninstall", "P4.5")


@module_app.command("list")
def module_list(ctx: typer.Context, db: DbOption = None) -> None:
    """List available and installed modules."""
    load_config(ctx, db_url=db)
    _not_implemented("module list", "P4.5")


@db_app.command("init")
def db_init(
    ctx: typer.Context,
    db: DbOption = None,
    with_demo: Annotated[bool | None, typer.Option("--with-demo/--without-demo")] = None,
) -> None:
    """Create a database and install the base module."""
    load_config(ctx, db_url=db, with_demo=with_demo)
    _not_implemented("db init", "P4.5")


@db_app.command("drop")
def db_drop(ctx: typer.Context, db: DbOption = None) -> None:
    """Drop a database and its file store."""
    load_config(ctx, db_url=db)
    _not_implemented("db drop", "P4.5")


@db_app.command("dump")
def db_dump(ctx: typer.Context, target: Path, db: DbOption = None) -> None:
    """Dump a database and its file store to an archive."""
    load_config(ctx, db_url=db)
    _not_implemented("db dump", "P4.5")


@db_app.command("load")
def db_load(ctx: typer.Context, source: Path, db: DbOption = None) -> None:
    """Restore a database from an archive."""
    load_config(ctx, db_url=db)
    _not_implemented("db load", "P4.5")


@db_app.command("duplicate")
def db_duplicate(ctx: typer.Context, target: str, db: DbOption = None) -> None:
    """Copy a database and its file store."""
    load_config(ctx, db_url=db)
    _not_implemented("db duplicate", "P4.5")


@i18n_app.command("export")
def i18n_export(
    ctx: typer.Context,
    module: str,
    lang: Annotated[str, typer.Option(help="Language code.")],
    db: DbOption = None,
) -> None:
    """Export a module's terms to a .po file."""
    load_config(ctx, db_url=db)
    _not_implemented("i18n export", "P7.6")


@i18n_app.command("import")
def i18n_import(
    ctx: typer.Context,
    module: str,
    lang: Annotated[str, typer.Option(help="Language code.")],
    db: DbOption = None,
) -> None:
    """Import translations from a module's .po file."""
    load_config(ctx, db_url=db)
    _not_implemented("i18n import", "P7.6")


def main() -> None:
    """Console-script entry point."""
    app()
