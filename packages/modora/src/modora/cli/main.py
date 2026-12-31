# SPDX-License-Identifier: Apache-2.0
"""Command definitions for ``modora``.

Commands that are not implemented yet are registered as stubs so ``--help`` documents the
whole interface. A stub exits with status 2 and names the PLAN task that implements it.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

import typer
from sqlalchemy.exc import SQLAlchemyError

from modora import __version__
from modora.cli.backup import backup_app
from modora.cli.service import service_app
from modora.config import OPTIONS, Config, ConfigError
from modora.log import setup_logging

if TYPE_CHECKING:
    from modora.modules import UpgradePlan

app = typer.Typer(
    name="modora",
    help="Modora: modular business applications in Python.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_enable=False,
)
module_app = typer.Typer(help="Install, upgrade, uninstall and list modules.", no_args_is_help=True)
db_app = typer.Typer(help="Create, drop, dump, load and duplicate databases.", no_args_is_help=True)
host_app = typer.Typer(help="Choose the database of each host name.", no_args_is_help=True)
filestore_app = typer.Typer(help="Move and check the files of attachments.", no_args_is_help=True)
i18n_app = typer.Typer(help="Export and import translations.", no_args_is_help=True)
web_app = typer.Typer(help="Build the web client of a source checkout.", no_args_is_help=True)
studio_app = typer.Typer(help="What was customized in the web client.", no_args_is_help=True)
app.add_typer(module_app, name="module")
app.add_typer(db_app, name="db")
app.add_typer(host_app, name="host")
app.add_typer(backup_app, name="backup")
app.add_typer(service_app, name="service")
app.add_typer(filestore_app, name="filestore")
app.add_typer(i18n_app, name="i18n")
app.add_typer(web_app, name="web")
app.add_typer(studio_app, name="studio")

DbOption = Annotated[
    str | None,
    typer.Option("--db", "-d", help="Database URL, or a name on the configured server."),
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


def _fail(message: str) -> None:
    typer.echo(f"error: {message}", err=True)
    raise typer.Exit(1)


@contextlib.contextmanager
def _errors() -> Iterator[None]:
    """Turn the errors of module and database operations into a message and exit status 1."""
    from modora.exceptions import UserError
    from modora.modules import DataError, ModuleError
    from modora.tools.filestore import StoreError

    try:
        yield
    except (ModuleError, DataError, UserError, StoreError, FileExistsError,
            FileNotFoundError) as exc:  # fmt: skip
        _fail(str(exc))
    except ValueError as exc:
        _fail(str(exc))
    except SQLAlchemyError as exc:
        _fail(f"database: {exc.__class__.__name__}: {str(exc).splitlines()[0]}")
    except Exception as exc:
        from modora.db.errors import DatabaseError

        if isinstance(exc, DatabaseError):
            _fail(f"database: {exc}")
        raise


def _database_url(config: Config, name: str | None) -> str:
    from modora.db.manage import resolve_url

    try:
        return resolve_url(config.db_url, name)
    except ValueError as exc:
        _fail(str(exc))
        raise


def _require_database(url: str) -> None:
    from modora.db.manage import database_exists

    if not database_exists(url):
        from sqlalchemy.engine import make_url

        _fail(f"database {make_url(url).database} does not exist (run `modora db init`)")


def _loader(ctx: typer.Context, config: Config, url: str, with_demo: bool | None = None) -> Any:
    """A loader whose connections are closed when the command ends, even on errors (an open
    SQLite file cannot be deleted on Windows)."""
    from modora.modules import Loader

    loader = Loader(
        url,
        addons_path=config.addons_path,
        data_dir=config.data_dir,
        with_demo=config.with_demo if with_demo is None else with_demo,
        allow_scripts=config.allow_scripts,
        storage=config.storage(),
    )
    ctx.call_on_close(loader.database.dispose)
    return loader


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
        if option.secret and value:
            shown = "(set)"
        typer.echo(f"{option.name:<{width}} = {shown}    # {config.source(option.name)}")


# ---------------------------------------------------------------- databases

NameArgument = Annotated[
    str | None, typer.Argument(help="Database name or URL (default: --db or the config).")
]
YesOption = Annotated[bool, typer.Option("--yes", "-y", help="Do not ask for confirmation.")]
DemoOption = Annotated[
    bool | None, typer.Option("--with-demo/--without-demo", help="Load demo data.")
]


def _command_setup(ctx: typer.Context, **cli: Any) -> Config:
    config = load_config(ctx, **cli)
    setup_logging(config)
    return config


@db_app.command("init")
def db_init(
    ctx: typer.Context,
    name: NameArgument = None,
    db: DbOption = None,
    addons_path: AddonsPathOption = None,
    with_demo: DemoOption = None,
    install: Annotated[
        list[str] | None, typer.Option("--install", "-i", help="Also install a module.")
    ] = None,
    admin_password: Annotated[
        str | None,
        typer.Option(
            "--admin-password",
            envvar="MODORA_ADMIN_PASSWORD",
            help="Password of the admin user (default: a random one, printed).",
        ),
    ] = None,
    if_needed: Annotated[
        bool, typer.Option("--if-needed", help="Leave an initialized database as it is.")
    ] = False,
) -> None:
    """Create a database and install the base module (and --install modules)."""
    import secrets

    from modora.db.manage import create_database, database_exists

    config = _command_setup(ctx, addons_path=addons_path, with_demo=with_demo)
    url = _database_url(config, name or db)
    password = admin_password or secrets.token_urlsafe(12)
    with _errors():
        if not database_exists(url):
            create_database(url)
        loader = _loader(ctx, config, url)
        if if_needed:
            with loader.database.cursor() as cr:
                if loader.is_initialized(cr):
                    typer.echo(f"database {loader.database.name} is initialized already")
                    return
        registry = loader.init(install or [])
        with registry.environment() as env:
            env.ref("base.user_admin").write({"password": password})
        loader.database.dispose()
    typer.echo(f"database {loader.database.name} initialized: {', '.join(registry.modules)}")
    if not admin_password:
        typer.echo(f"admin login: admin, password: {password}")


@db_app.command("drop")
def db_drop(
    ctx: typer.Context, name: NameArgument = None, db: DbOption = None, yes: YesOption = False
) -> None:
    """Drop a database and its file store."""
    from modora.db import Database
    from modora.db.hosts import HostTable
    from modora.db.manage import drop_database, resolve_url

    config = _command_setup(ctx)
    url = _database_url(config, name or db)
    database = Database(url)
    database.dispose()
    if not yes:
        typer.confirm(f"Drop database {database.name} and its file store?", abort=True)
    with _errors():
        if not drop_database(url):
            _fail(f"database {database.name} does not exist")
    store = config.storage().store(database)
    if store is not None:
        with _errors():
            store.remove_all()
    typer.echo(f"database {database.name} dropped")
    if resolve_url(config.db_url, database.name) == url:  # next to the one that lists the hosts
        with _errors():
            hosts = HostTable(config.db_url).forget_database(database.name)
        if hosts:
            typer.echo(f"host names removed: {', '.join(hosts)}")


@db_app.command("dump")
def db_dump(
    ctx: typer.Context,
    target: Annotated[Path, typer.Argument(help="Archive to write (.zip).")],
    name: NameArgument = None,
    db: DbOption = None,
    addons_path: AddonsPathOption = None,
) -> None:
    """Dump a database and its file store to a portable archive."""
    from modora.modules.archive import dump

    config = _command_setup(ctx, addons_path=addons_path)
    url = _database_url(config, name or db)
    with _errors():
        _require_database(url)
        loader = _loader(ctx, config, url)
        manifest = dump(loader, target)
        loader.database.dispose()
    typer.echo(
        f"database {loader.database.name} dumped to {target} "
        f"({len(manifest['tables'])} tables, {len(manifest['modules'])} modules)"
    )


@db_app.command("load")
def db_load(
    ctx: typer.Context,
    source: Annotated[Path, typer.Argument(help="Archive written by `modora db dump`.")],
    name: NameArgument = None,
    db: DbOption = None,
    addons_path: AddonsPathOption = None,
) -> None:
    """Restore an archive into a new (or empty) database."""
    from modora.db.manage import create_database, database_exists
    from modora.modules.archive import load

    config = _command_setup(ctx, addons_path=addons_path)
    url = _database_url(config, name or db)
    with _errors():
        if not database_exists(url):
            create_database(url)
        loader = _loader(ctx, config, url)
        registry = load(loader, source)
        loader.database.dispose()
    typer.echo(f"database {loader.database.name} loaded from {source}: {len(registry)} models")


@db_app.command("duplicate")
def db_duplicate(
    ctx: typer.Context,
    target: Annotated[str, typer.Argument(help="Name or URL of the new database.")],
    name: NameArgument = None,
    db: DbOption = None,
    addons_path: AddonsPathOption = None,
) -> None:
    """Copy a database and its file store (the copy gets a new database.uuid)."""
    import uuid

    from modora.db import Database
    from modora.db.manage import copy_database
    from modora.tools.filestore import copy_files

    config = _command_setup(ctx, addons_path=addons_path)
    source_url = _database_url(config, name or db)
    target_url = _database_url(config, target)
    with _errors():
        copy_database(source_url, target_url)
        source, copy = Database(source_url), Database(target_url)
        source.dispose()
        storage = config.storage()
        files, copied = storage.store(source), storage.store(copy)
        if files is not None and copied is not None:
            copy_files(files, copied)
        loader = _loader(ctx, config, target_url)
        with loader.registry().environment() as env:
            env["sys.config"].set_param("database.uuid", str(uuid.uuid4()))
        loader.database.dispose()
    typer.echo(f"database {source.name} copied to {copy.name}")


# ---------------------------------------------------------------- file store
FolderOrBucket = "`folder` (under data_dir) or s3://<bucket>[/<prefix>]"


def _files(ctx: typer.Context, name: str | None, db: str | None) -> tuple[Config, Any, set[str]]:
    """The configuration, the database and the files its attachments use."""
    import sqlalchemy as sa

    from modora.db import Database

    config = _command_setup(ctx)
    url = _database_url(config, name or db)
    _require_database(url)
    database = Database(url)
    ctx.call_on_close(database.dispose)
    path = sa.column("store_path")
    stmt = sa.select(path).select_from(sa.table("sys_attachment", path)).where(path.is_not(None))
    with database.cursor() as cr:
        return config, database, set(cr.execute(stmt.distinct()).scalars())


# ---------------------------------------------------------------- host names


HostArgument = Annotated[str, typer.Argument(help="Host name, like shop.example.com.")]


def _set_address(
    ctx: typer.Context, config: Config, url: str, *, new: str | None, old: str | None,
    force: bool = False,
) -> str | None:  # fmt: skip
    """Make ``new`` the address in the links of a database (``web.base_url``), unless somebody
    chose another one there. Returns the address in use."""
    with _loader(ctx, config, url).registry().environment() as env:
        params = env["sys.config"]
        current = params.get_param("web.base_url") or None
        if force or not current or current.rstrip("/") == f"https://{old}":
            current = f"https://{new}" if new else None
            params.set_param("web.base_url", current)
    return current


@host_app.command("add")
def host_add(
    ctx: typer.Context,
    host: HostArgument,
    database: Annotated[str, typer.Argument(help="Name of the database it shows.")],
    db: DbOption = None,
    addons_path: AddonsPathOption = None,
    main: Annotated[
        bool, typer.Option("--main", help="Use this name in links (default: the first one).")
    ] = False,
) -> None:
    """Show a database at a host name. Running servers follow within seconds."""
    from modora.db.hosts import HostTable, normalize_host
    from modora.db.manage import database_name, resolve_url

    config = _command_setup(ctx, addons_path=addons_path)
    home = _database_url(config, db)
    with _errors():
        name = normalize_host(host)
        url = resolve_url(home, database)
        _require_database(url)
        database = database_name(url) or database
        if resolve_url(home, database) != url:
            _fail(
                f"{database} is not next to the configured database, so this server cannot show it"
            )
        if not _loader(ctx, config, url).is_initialized():
            _fail(f"database {database} is not initialized (run `modora db init {database}`)")
        added, before = HostTable(home).add(name, database, main=main)
        address = None
        if added.is_main:
            address = _set_address(
                ctx, config, url, new=added.name, old=before.name if before else None, force=main
            )
    typer.echo(f"{added.name} shows {database}")
    if address:
        typer.echo(f"links in emails start with {address}")


@host_app.command("remove")
def host_remove(
    ctx: typer.Context, host: HostArgument, db: DbOption = None,
    addons_path: AddonsPathOption = None,
) -> None:  # fmt: skip
    """Forget a host name."""
    from modora.db.hosts import HostTable
    from modora.db.manage import database_exists, resolve_url

    config = _command_setup(ctx, addons_path=addons_path)
    home = _database_url(config, db)
    with _errors():
        table = HostTable(home)
        gone, main = table.remove(host)
        url = resolve_url(home, gone.database)
        if gone.is_main and database_exists(url):
            address = _set_address(ctx, config, url, new=main.name if main else None, old=gone.name)
            if address:
                typer.echo(f"links of {gone.database} start with {address}")
    typer.echo(f"{gone.name} removed from {gone.database}")
    if not table.all():
        typer.echo("no host name is listed any more: dbfilter alone chooses the database")


@host_app.command("list")
def host_list(ctx: typer.Context, db: DbOption = None) -> None:
    """List the host names and their databases (* marks the one used in links)."""
    from modora.db.hosts import HostTable

    config = _command_setup(ctx)
    with _errors():
        hosts = HostTable(_database_url(config, db)).all()
    if not hosts:
        typer.echo("no host name is listed: dbfilter alone chooses the database")
        return
    width = max(len(h.name) for h in hosts)
    for h in hosts:
        typer.echo(f"{'*' if h.is_main else ' '} {h.name:<{width}}  {h.database}")


@filestore_app.command("copy")
def filestore_copy(
    ctx: typer.Context,
    name: NameArgument = None,
    to: Annotated[str, typer.Option("--to", help=f"Where to: {FolderOrBucket}.")] = "",
    source: Annotated[
        str, typer.Option("--from", help="Where from (default: the option file_store).")
    ] = "",
    threads: Annotated[int, typer.Option(help="Files copied at a time.")] = 8,
    db: DbOption = None,
) -> None:
    """Copy the files a store does not have yet; started again, it goes on where it was."""
    from modora.tools.filestore import copy_files

    if not to:
        _fail(f"say where to with --to: {FolderOrBucket}")
    with _errors():
        config, database, used = _files(ctx, name, db)
        storage = config.storage()
        places = [storage.url if not place else "" if place == "folder" else place
                  for place in (source, to)]  # fmt: skip
        if places[0] == places[1]:
            _fail("the files are there already: choose another place with --to")
        origin, target = (storage.at(place).store(database) for place in places)
        assert origin is not None
        assert target is not None
        if places[1] and target.bucket.create():  # type: ignore[union-attr]
            typer.echo(f"created the bucket of {places[1]}")

        def progress(done: int, total: int) -> None:
            if done % 1000 == 0:
                typer.echo(f"{done} of {total} files")

        copied, there, damaged = copy_files(origin, target, threads=threads, progress=progress)
        missing = sorted(used.difference(target.files(), damaged))
    typer.echo(f"copied {copied} files to {target!r}; {there} were there already")
    for text, names in (("damaged, not copied", damaged), ("used but missing", missing)):
        for path in names:
            typer.echo(f"{text}: {path}", err=True)
    if damaged or missing:
        raise typer.Exit(1)


@filestore_app.command("check")
def filestore_check(
    ctx: typer.Context,
    name: NameArgument = None,
    source: Annotated[
        str, typer.Option("--in", help="Which store (default: the option file_store).")
    ] = "",
    threads: Annotated[int, typer.Option(help="Files read at a time.")] = 8,
    db: DbOption = None,
) -> None:
    """Read every file the attachments use and compare it with its hash."""
    from modora.tools.filestore import check_files

    with _errors():
        config, database, used = _files(ctx, name, db)
        storage = config.storage()
        if source:
            storage = storage.at("" if source == "folder" else source)
        store = storage.store(database)
        assert store is not None
        problems = check_files(store, sorted(used), threads=threads)
    for path, problem in sorted(problems.items()):
        typer.echo(f"{problem}: {path}", err=True)
    typer.echo(f"{len(used) - len(problems)} of {len(used)} files are as they were stored")
    if problems:
        raise typer.Exit(1)


@filestore_app.command("create")
def filestore_create(ctx: typer.Context) -> None:
    """Create the bucket of the option file_store if it does not exist."""
    config = _command_setup(ctx)
    with _errors():
        if not config.file_store:
            _fail("file_store names no bucket")
        bucket = config.storage().bucket
        typer.echo(f"bucket {bucket.name} {'created' if bucket.create() else 'exists'}")


# ---------------------------------------------------------------- modules


def _module_command(
    ctx: typer.Context,
    name: str | None,
    db: str | None,
    addons_path: list[str] | None,
    with_demo: bool | None = None,
) -> Any:
    config = _command_setup(ctx, addons_path=addons_path, with_demo=with_demo)
    url = _database_url(config, name or db)
    _require_database(url)
    return _loader(ctx, config, url)


@module_app.command("install")
def module_install(
    ctx: typer.Context,
    modules: ModulesArgument,
    db: DbOption = None,
    addons_path: AddonsPathOption = None,
    with_demo: DemoOption = None,
) -> None:
    """Install modules (and the modules they depend on)."""
    with _errors():
        loader = _module_command(ctx, None, db, addons_path, with_demo)
        before = set(loader.installed())
        registry = loader.install(modules)
        loader.database.dispose()
    new = [name for name in registry.modules if name not in before]
    typer.echo(f"installed: {', '.join(new)}" if new else "nothing to install")


@module_app.command("upgrade")
def module_upgrade(
    ctx: typer.Context,
    modules: Annotated[
        list[str] | None, typer.Argument(help="Module names (default: every installed module).")
    ] = None,
    db: DbOption = None,
    addons_path: AddonsPathOption = None,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Only show what would change: nothing runs or is locked."),
    ] = False,
) -> None:
    """Upgrade modules and those depending on them: migrations, schema and data."""
    with _errors():
        loader = _module_command(ctx, None, db, addons_path)
        names = list(modules) if modules else None
        if dry_run:
            _show_plan(loader.plan_upgrade(names))
            loader.database.dispose()
            return
        loader.upgrade(names)
        loader.database.dispose()
    typer.echo(f"upgraded: {', '.join(names) if names else 'all modules'}")


def _show_plan(plan: UpgradePlan) -> None:
    """Print what an upgrade would do, the data it would delete last."""
    typer.echo("modules:")
    for name, installed, available in plan.modules:
        change = f"{installed} -> {available}" if installed != available else installed
        typer.echo(f"  {name}  {change}")
    if plan.new:
        typer.echo(f"installs: {', '.join(plan.new)}")
    if plan.migrations:
        typer.echo("runs:")
        for script in plan.migrations:
            typer.echo(f"  {script}")
    if plan.creates:
        tables = sorted({entry.partition(".")[0] for entry in plan.creates if "." not in entry})
        columns = [entry for entry in plan.creates if "." in entry]
        typer.echo(f"creates: {len(tables)} tables, {len(columns)} columns")
        for entry in [*tables, *columns]:
            typer.echo(f"  {entry}")
    if plan.drops:
        typer.echo("drops, unless a migration script renames them first:")
        for entry, count in plan.drops:
            kind = "values" if "." in entry else "rows"
            typer.echo(f"  {entry}  ({count} {kind} would be deleted)")
    else:
        typer.echo("drops: nothing")
    typer.echo("dry run: nothing was changed")


@module_app.command("uninstall")
def module_uninstall(
    ctx: typer.Context,
    modules: ModulesArgument,
    db: DbOption = None,
    addons_path: AddonsPathOption = None,
    yes: YesOption = False,
) -> None:
    """Uninstall modules and every module depending on them (their data is deleted)."""
    with _errors():
        loader = _module_command(ctx, None, db, addons_path)
        installed = loader.installed()
        for name in modules:
            if name not in installed:
                _fail(f"module {name!r} is not installed")
        targets = sorted(loader._dependents(installed, modules))
        if not yes:
            typer.confirm(
                f"Uninstall {', '.join(targets)} and delete their data and tables?", abort=True
            )
        loader.uninstall(modules)
        loader.database.dispose()
    typer.echo(f"uninstalled: {', '.join(targets)}")


@module_app.command("on")
def module_on(
    ctx: typer.Context,
    modules: ModulesArgument,
    db: DbOption = None,
    addons_path: AddonsPathOption = None,
) -> None:
    """Switch connections on: the modules that join two installed apps."""
    with _errors():
        loader = _module_command(ctx, None, db, addons_path)
        for name in modules:
            if name in loader.addons and not loader.addons[name].manifest.connects:
                _fail(f"module {name!r} is not a connection: use `modora module install`")
        loader.install(modules)
        loader.database.dispose()
    typer.echo(f"on: {', '.join(modules)}")


@module_app.command("off")
def module_off(
    ctx: typer.Context,
    modules: ModulesArgument,
    db: DbOption = None,
    addons_path: AddonsPathOption = None,
) -> None:
    """Switch connections off. What they made stays, for when they are on again."""
    with _errors():
        loader = _module_command(ctx, None, db, addons_path)
        loader.switch_off(modules)
        loader.database.dispose()
    typer.echo(f"off: {', '.join(modules)}")


@module_app.command("list")
def module_list(
    ctx: typer.Context,
    db: DbOption = None,
    addons_path: AddonsPathOption = None,
    installed_only: Annotated[
        bool, typer.Option("--installed", help="Only installed modules.")
    ] = False,
) -> None:
    """List available and installed modules."""
    with _errors():
        loader = _module_command(ctx, None, db, addons_path)
        installed = loader.installed()
        loader.database.dispose()
    rows = []
    for name in sorted(set(loader.addons) | set(installed)):
        addon = loader.addons.get(name)
        row = installed.get(name)
        if installed_only and row is None:
            continue
        state = row.state if row else "uninstalled"
        version = row.version if row else ""
        available = addon.manifest.version if addon else "(missing)"
        if row and addon and row.version != addon.manifest.version:
            state += " (upgrade available)"
        if addon and addon.manifest.incompatible:
            state += f" (needs Modora {addon.manifest.modora})"
        title = addon.manifest.title if addon else ""
        rows.append((name, state, version or "", available, title))
    header = ("module", "state", "installed", "available", "name")
    widths = [max(len(str(r[i])) for r in [header, *rows]) for i in range(4)]
    for row in [header, *rows]:
        cells = [str(cell).ljust(width) for cell, width in zip(row, widths, strict=False)]
        typer.echo("  ".join([*cells, row[4]]).rstrip())


# ---------------------------------------------------------------- web client


@web_app.command("build")
def web_build(
    force: Annotated[bool, typer.Option("--force", help="Build even if up to date.")] = False,
) -> None:
    """Build the web client from frontend/ (pnpm install + pnpm build).

    Only a source checkout has frontend/; installed packages ship the built client.
    """
    from modora.cli import webclient

    frontend = webclient.checkout_frontend()
    if frontend is None:
        _fail(
            "no frontend/ folder: this is not a source checkout "
            "(installed packages ship the built web client)"
        )
        return
    try:
        built = webclient.ensure_built(frontend, force=force, echo=typer.echo)
    except webclient.BuildError as exc:
        _fail(str(exc))
        raise
    typer.echo(f"web client built in {webclient.DIST}" if built else "web client is up to date")


def _auto_build_web(build: bool | None) -> None:
    """Before ``modora run`` in a source checkout: build the web client when it is missing or
    out of date (``--build``: always; ``--no-build``: never). Without ``--build``, a failure
    is a warning and the server starts anyway."""
    if build is False:
        return
    from modora.cli import webclient

    frontend = webclient.checkout_frontend()
    if frontend is None:
        if build:
            _fail("--build: no frontend/ folder (this is not a source checkout)")
        return

    def echo(message: str) -> None:
        typer.echo(message, err=True)

    try:
        webclient.ensure_built(frontend, force=bool(build), echo=echo)
    except webclient.BuildError as exc:
        if build:
            _fail(str(exc))
        echo(f"warning: {exc}; serving the web client as it is (see `modora web build`)")


# ---------------------------------------------------------------- shell


@app.command()
def introspect(
    ctx: typer.Context,
    db: DbOption = None,
    addons_path: AddonsPathOption = None,
    model: Annotated[
        list[str] | None, typer.Option("--model", "-m", help="A model to describe (repeatable).")
    ] = None,
    addon: Annotated[
        str | None, typer.Option(help="Only the models this addon defines or extends.")
    ] = None,
    private: Annotated[
        bool, typer.Option("--private", help="Also the methods whose names start with _.")
    ] = False,
    arch: Annotated[
        bool, typer.Option("--arch", help="Also each model's combined view architectures.")
    ] = False,
    output: Annotated[
        Path | None, typer.Option("--output", "-o", help="Write the JSON to this file.")
    ] = None,
) -> None:
    """Describe the database's models (fields, methods, views) as JSON, for developers and
    coding agents writing addons."""
    import json

    from modora.orm import SUPERUSER_ID, Environment
    from modora.tools.introspect import introspect as describe

    config = _command_setup(ctx, addons_path=addons_path)
    url = _database_url(config, db)
    with _errors():
        _require_database(url)
        registry = _loader(ctx, config, url).registry()
        cr = registry.cursor()
        try:
            env = Environment(cr, SUPERUSER_ID, {}, su=True)
            try:
                result = describe(env, model or None, addon=addon, private=private, arch=arch)
            except ValueError as exc:
                _fail(str(exc))
                raise
        finally:
            cr.close()
    text = json.dumps(result, indent=2, ensure_ascii=False, default=str)
    if output:
        output.write_text(text + "\n", encoding="utf-8")
        typer.echo(f"described {len(result['models'])} models in {output}")
    else:
        typer.echo(text)


@app.command()
def shell(
    ctx: typer.Context,
    db: DbOption = None,
    addons_path: AddonsPathOption = None,
    interface: Annotated[
        str, typer.Option(help="auto, ipython, ptpython or python (the standard console).")
    ] = "auto",
) -> None:
    """Open an interactive Python shell with `env` bound to a database.

    Standard input that is not a terminal is run as a script.
    """
    from modora import api, fields, models
    from modora.cli import shell as shell_module
    from modora.orm import SUPERUSER_ID, Command, Environment
    from modora.tools import sql

    config = _command_setup(ctx, addons_path=addons_path)
    url = _database_url(config, db)
    with _errors():
        _require_database(url)
        loader = _loader(ctx, config, url)
        registry = loader.registry()
    cr = registry.cursor()
    try:
        env = Environment(cr, SUPERUSER_ID, {}, su=True)
        namespace = {
            "env": env, "registry": registry, "Command": Command, "fields": fields,
            "models": models, "api": api, "sql": sql,
        }  # fmt: skip
        banner = shell_module.BANNER.format(
            database=loader.database.name, count=len(registry.modules), user="superuser"
        )
        shell_module.start(namespace, interface, banner)
    finally:
        cr.close()
        loader.database.dispose()


@app.command()
def run(
    ctx: typer.Context,
    db: DbOption = None,
    addons_path: AddonsPathOption = None,
    workers: Annotated[int | None, typer.Option(help="HTTP worker processes.")] = None,
    http_port: Annotated[int | None, typer.Option("--port", "-p", help="HTTP port.")] = None,
    http_host: Annotated[str | None, typer.Option("--host", help="Interface to bind.")] = None,
    server: Annotated[
        str, typer.Option(help="granian (default) or uvicorn.", case_sensitive=False)
    ] = "granian",
    dev: Annotated[
        list[str] | None,
        typer.Option("--dev", help="Developer feature: reload, debug (repeatable)."),
    ] = None,
    install: Annotated[
        list[str] | None, typer.Option("--install", "-i", help="Install a module first.")
    ] = None,
    upgrade: Annotated[
        list[str] | None, typer.Option("--upgrade", "-u", help="Upgrade a module first.")
    ] = None,
    with_demo: DemoOption = None,
    job_workers: Annotated[
        int | None, typer.Option("--job-workers", help="Job worker threads to run as well.")
    ] = None,
    build: Annotated[
        bool | None,
        typer.Option(
            "--build/--no-build",
            help="Source checkout: build the web client first (default: when it is missing "
            "or out of date).",
        ),
    ] = None,
) -> None:
    """Run the HTTP server (serves --db and the databases next to it that match dbfilter)."""
    from modora.http.serve import serve

    if server not in ("granian", "uvicorn"):
        _fail(f"unknown server {server!r} (use granian or uvicorn)")
    _auto_build_web(build)
    config = _command_setup(
        ctx, addons_path=addons_path, workers=workers, http_port=http_port,
        http_host=http_host, dev=dev, with_demo=with_demo, job_workers=job_workers,
    )  # fmt: skip
    url = _database_url(config, db)
    if install or upgrade:
        from modora.db.manage import create_database, database_exists

        with _errors():
            if not database_exists(url):
                create_database(url)
            loader = _loader(ctx, config, url)
            if not loader.is_initialized():
                import secrets

                given = os.environ.get("MODORA_ADMIN_PASSWORD")
                password = given or secrets.token_urlsafe(12)
                with loader.init(install or []).environment() as env:
                    env.ref("base.user_admin").write({"password": password})
                if not given:
                    typer.echo(f"admin login: admin, password: {password}", err=True)
            elif install:
                loader.install(install)
            if upgrade:
                loader.upgrade(upgrade)
            loader.database.dispose()
    config = _command_setup(
        ctx, db_url=url, addons_path=addons_path, workers=workers, http_port=http_port,
        http_host=http_host, dev=dev, with_demo=with_demo, job_workers=job_workers,
    )  # fmt: skip
    typer.echo(f"serving on http://{config.http_host}:{config.http_port} ({server})", err=True)
    runner = start_job_workers(config) if config.job_workers else None
    try:
        serve(config, server=server, replace=runner is None)  # type: ignore[arg-type]
    finally:
        if runner is not None:
            # a process that ends under its threads cuts off the job they are at; one that takes
            # longer is, and is done again
            runner.stop(wait=JOBS_END)
            runner.registries.close()


@app.command()
def jobs(
    ctx: typer.Context,
    db: DbOption = None,
    addons_path: AddonsPathOption = None,
    concurrency: Annotated[int, typer.Option(help="Parallel job worker threads.")] = 1,
    queue: Annotated[
        list[str] | None, typer.Option("--queue", "-q", help="Only this queue (repeatable).")
    ] = None,
    once: Annotated[
        bool, typer.Option("--once", help="Run the due jobs and crons, then exit.")
    ] = False,
    timeout: Annotated[
        float, typer.Option(help="Seconds after which a started job counts as lost.")
    ] = 3600.0,
) -> None:
    """Run job and cron workers: for the database of -d, else for all that this installation
    serves (the configured one, those with a host name, those a chosen dbfilter matches)."""
    from functools import partial

    from modora.db.hosts import databases_with_jobs
    from modora.jobs import JobRunner
    from modora.modules import Registries

    config = _command_setup(ctx, addons_path=addons_path)
    url = _database_url(config, db)
    with _errors():
        _require_database(url)
        registries = Registries(
            addons_path=config.addons_path,
            data_dir=config.data_dir,
            allow_scripts=config.allow_scripts,
            pool=job_pool(config, concurrency),
            storage=config.storage(),
        )
        ctx.call_on_close(registries.close)
        runner = JobRunner(
            registries, [url] if db else partial(databases_with_jobs, config),
            concurrency=concurrency, queues=queue, timeout=timeout, idle=config.db_idle * 60,
        )  # fmt: skip
        if once:
            ran = runner.run_pending()
            typer.echo(f"{ran} job(s) ran")
            return
        _serve_jobs(runner)


def _serve_jobs(runner: Any) -> None:
    """Serve jobs until SIGINT/SIGTERM."""
    import signal

    def stop(*_: Any) -> None:
        runner.stop()

    previous = {sig: signal.signal(sig, stop) for sig in (signal.SIGINT, signal.SIGTERM)}
    typer.echo(f"job workers running ({runner.concurrency} threads); Ctrl+C stops", err=True)
    try:
        runner.serve()
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


JOBS_END = 8.0
"""Seconds ``modora run`` gives its running jobs when it stops (containers get ten)."""


def job_pool(config: Config, concurrency: int) -> dict[str, Any]:
    """Connections for ``concurrency`` jobs at a time, the scheduler and the listener. A job
    waits longer for one than a request: nobody is looking at it."""
    pool = config.pool()
    needed = concurrency + 2 - pool["pool_size"]
    return {**pool, "max_overflow": max(pool["max_overflow"], needed), "pool_timeout": 30}


def start_job_workers(config: Config) -> Any:
    """``modora run --job-workers N``: job workers in threads of the serving process, for all
    databases that ``modora jobs`` serves with this configuration."""
    import threading
    from functools import partial

    from modora.db.hosts import databases_with_jobs
    from modora.jobs import JobRunner
    from modora.modules import Registries

    registries = Registries(
        addons_path=config.addons_path, data_dir=config.data_dir,
        allow_scripts=config.allow_scripts, pool=job_pool(config, int(config.job_workers)),
        storage=config.storage(),
    )  # fmt: skip
    runner = JobRunner(
        registries, partial(databases_with_jobs, config), concurrency=int(config.job_workers),
        idle=config.db_idle * 60,
    )  # fmt: skip
    thread = threading.Thread(target=runner.serve, name="modora-jobs", daemon=True)
    thread.start()
    return runner


@app.command("test")
def run_tests(
    ctx: typer.Context,
    db: DbOption = None,
    addons_path: AddonsPathOption = None,
    tags: Annotated[
        str | None,
        typer.Option(
            help="Tests to run, comma-separated specs: tag, -tag, /module, "
            "/module:Class.method (see the testing guide)."
        ),
    ] = None,
    install: Annotated[
        list[str] | None,
        typer.Option("--install", "-i", help="Install a module first (repeatable)."),
    ] = None,
    with_demo: Annotated[
        bool, typer.Option("--with-demo/--without-demo", help="Demo data for new databases.")
    ] = True,
) -> None:
    """Run the tests of installed modules against a database (created when missing)."""
    from modora.db.manage import create_database, database_exists
    from modora.tests.runner import parse_tags
    from modora.tests.runner import run_tests as run

    config = _command_setup(ctx, addons_path=addons_path)
    url = _database_url(config, db)
    modules = list(install or [])
    modules += [s.module for s in parse_tags(tags) if s.module and not s.negative]
    with _errors():
        if not database_exists(url):
            create_database(url)
        loader = _loader(ctx, config, url, with_demo=with_demo)
        if not loader.is_initialized():
            registry = loader.init(list(dict.fromkeys(modules)))
        else:
            missing = [m for m in dict.fromkeys(modules) if m not in loader.installed()]
            registry = loader.install(missing) if missing else loader.registry()
    result = run(registry, tags)
    loader.database.dispose()
    if not result.wasSuccessful():
        raise typer.Exit(1)
    if not result.testsRun:
        typer.echo("no tests selected", err=True)


@app.command()
def scaffold(
    name: Annotated[str, typer.Argument(help="Module name (lowercase, underscores).")],
    dest: Annotated[
        Path, typer.Argument(help="Folder to create the module in (an addons path).")
    ] = Path("addons"),
    model: Annotated[
        str | None, typer.Option(help="Name of its first model (default: <name>.item).")
    ] = None,
    title: Annotated[
        str | None, typer.Option(help="Display name (default: from the name).")
    ] = None,
    license: Annotated[
        str, typer.Option("--license", help="SPDX license identifier of the module.")
    ] = "Apache-2.0",
) -> None:
    """Create a new module: a Python project with a model (fields, actions, views), its access
    rule, menus, tests and a README, ready to install and test."""
    from modora.cli.scaffold import ScaffoldError, names_for
    from modora.cli.scaffold import scaffold as write_addon

    try:
        names = names_for(
            name, model=model, title=title, license=license, addons_parent=dest.as_posix()
        )
        written = write_addon(dest, names)
    except ScaffoldError as exc:
        _fail(str(exc))
        return
    target = dest / name
    typer.echo(f"created {target} ({len(written)} files, model {names.model})")
    typer.echo("next:")
    typer.echo(f"  modora run -d {name} --addons-path {dest.as_posix()} -i {name}")
    typer.echo(f"  modora test -d test_{name} --addons-path {dest.as_posix()} --tags /{name}")


@i18n_app.command("export")
def i18n_export(
    ctx: typer.Context,
    module: Annotated[str, typer.Argument(help="Module name.")],
    lang: Annotated[str, typer.Option(help="Language code, e.g. fr or fr_CA.")],
    db: DbOption = None,
    addons_path: AddonsPathOption = None,
    output: Annotated[
        Path | None, typer.Option("--output", "-o", help="File to write (default: i18n/<lang>.po).")
    ] = None,
) -> None:
    """Write a module's terms (code, views, fields, data) to a .po file, keeping existing
    translations."""
    from modora.orm import SUPERUSER_ID, Environment
    from modora.tools.i18n import export_po

    with _errors():
        loader = _module_command(ctx, None, db, addons_path)
        if module not in loader.installed():
            _fail(f"module {module!r} is not installed in this database")
        registry = loader.registry()
        with registry.cursor() as cr:
            target = export_po(Environment(cr, SUPERUSER_ID, {}, su=True), module, lang, output)
        loader.database.dispose()
    typer.echo(f"terms of {module} written to {target}")


@i18n_app.command("check")
def i18n_check(
    ctx: typer.Context,
    lang: Annotated[str, typer.Option(help="Language code, e.g. ar.")],
    modules: Annotated[
        list[str] | None, typer.Argument(help="Module names (default: every installed one).")
    ] = None,
    db: DbOption = None,
    addons_path: AddonsPathOption = None,
) -> None:
    """List the terms without a translation; the exit code is 1 when there are any."""
    from modora.orm import SUPERUSER_ID, Environment
    from modora.tools.i18n import untranslated

    count = 0
    with _errors():
        loader = _module_command(ctx, None, db, addons_path)
        registry = loader.registry()
        with registry.cursor() as cr:
            env = Environment(cr, SUPERUSER_ID, {}, su=True)
            for module in modules or registry.modules:
                missing = untranslated(env, module, lang)
                count += len(missing)
                for source, places in missing.items():
                    text = source if isinstance(source, str) else " / ".join(source)
                    typer.echo(f"{module}: {text!r} ({places[0]})")
        loader.database.dispose()
    if count:
        typer.echo(f"{count} texts are not translated into {lang}", err=True)
        raise typer.Exit(1)
    typer.echo(f"every text is translated into {lang}")


@i18n_app.command("import")
def i18n_import(
    ctx: typer.Context,
    module: Annotated[str, typer.Argument(help="Module name.")],
    lang: Annotated[str, typer.Option(help="Language code, e.g. fr_FR.")],
    db: DbOption = None,
    addons_path: AddonsPathOption = None,
    file: Annotated[
        Path | None, typer.Option("--file", "-f", help=".po file (default: the module's).")
    ] = None,
) -> None:
    """Load the translations of a module's data records from a .po file into the database."""
    from modora.orm import SUPERUSER_ID, Environment
    from modora.tools.i18n import import_po

    with _errors():
        loader = _module_command(ctx, None, db, addons_path)
        registry = loader.registry()
        with registry.cursor() as cr:
            count = import_po(Environment(cr, SUPERUSER_ID, {}, su=True), module, lang, file)
        loader.database.dispose()
    typer.echo(f"{count} translated value(s) of {module} loaded for {lang}")


@studio_app.command("export")
def studio_export(
    ctx: typer.Context,
    name: Annotated[str, typer.Argument(help="Module name (lowercase, underscores).")],
    dest: Annotated[
        Path, typer.Argument(help="Folder to write the module in (an addons path).")
    ] = Path("addons"),
    title: Annotated[
        str | None, typer.Option(help="Display name (default: from the name).")
    ] = None,
    scripts: Annotated[bool, typer.Option("--scripts", help="The scripts too.")] = False,
    db: DbOption = None,
    addons_path: AddonsPathOption = None,
) -> None:
    """Write the customizations of a database (screens, custom fields, actions, automation
    rules, menus) as a module to install in others."""
    from modora.exceptions import UserError, ValidationError
    from modora.orm import SUPERUSER_ID, Environment

    with _errors():
        loader = _module_command(ctx, None, db, addons_path)
        if "studio" not in loader.installed():
            _fail("the module studio is not installed in this database: nothing was customized")
        from modora.addons.studio.export import export, write

        registry = loader.registry()
        try:
            with registry.cursor() as cr:
                env = Environment(cr, SUPERUSER_ID, {}, su=True)
                result = export(env, name, title=title, scripts=scripts)
            target = write(result, dest)
        except (UserError, ValidationError) as error:
            _fail(str(error))
            return
        finally:
            loader.database.dispose()
    made = ", ".join(f"{count} {kind}" for kind, count in result.counts.items())
    typer.echo(f"created {target} ({made})")
    for line in result.left_out:
        typer.echo(f"left out: {line}")
    typer.echo(f"next: modora module install {name} -d other --addons-path {dest.as_posix()}")


def main() -> None:
    """Console-script entry point."""
    app()
