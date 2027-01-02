# SPDX-License-Identifier: Apache-2.0
"""Installing, upgrading and uninstalling modules in a database.

:class:`Loader` works on one database. Every operation runs in one transaction (SQLite commits
early when a table must be rebuilt) and follows the same pipeline::

    1. resolve the module set (dependencies first) and compose a new registry
    2. pre_init hooks (installed modules) or pre-migrations (upgraded modules)
    3. schema sync, then drop the tables and columns of models and fields that disappeared
    4. reflect the registry in sys.model / sys.model.field, refresh the sys.module catalogue
    5. per module, in order: data files (+ demo), post-migrations or post_init hook
    6. end-migrations, then bump the registry sequence so other processes reload

Uninstalling deletes the modules' data records, then drops their tables and columns.

A connection (a manifest with ``connects``) can be switched ``off``: it stays installed, so every
operation here works on it like on the others and keeps its tables, columns and data, but the
registry that runs is composed without it (:meth:`Loader._settle`, ARCHITECTURE §5.11).
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa

from modora.db import Cursor, Database
from modora.db.functions import sync_id_sequence
from modora.modules.data_loader import load_files
from modora.modules.discovery import (
    Addon,
    ModuleError,
    discover,
    import_addon,
    model_definitions,
    resolve_order,
)
from modora.modules.manifest import parse_version
from modora.modules.migrations import STAGES, migration_scripts, run_scripts
from modora.orm import live
from modora.orm.environment import SUPERUSER_ID, Environment
from modora.orm.fields import Datetime
from modora.orm.guards import sync_guards
from modora.orm.registry import Registry, module_of
from modora.orm.schema import (
    drop_columns,
    drop_tables,
    fill_since,
    missing_schema,
    relax_columns,
)
from modora.orm.search_index import sync_search
from modora.tools.filestore import Storage
from modora.views import view_records

if TYPE_CHECKING:
    from modora.config import Config

__all__ = [
    "OFF",
    "DatabaseNewer",
    "DatabaseNotInitialized",
    "DatabaseOutdated",
    "Loader",
    "ModuleRow",
    "UpgradePlan",
    "read_sequence",
]

_logger = logging.getLogger(__name__)

LOADING = "module_loading"
"""Context key of the environments that install, update and uninstall modules (their data
changes are not audited, :mod:`modora.addons.base.models.sys_audit`)."""

_MODULE_TABLE = sa.table(
    "sys_module", sa.column("name"), sa.column("state"), sa.column("version"), sa.column("demo")
)
_SIGNAL = sa.Table(
    "sys_registry_signal",
    sa.MetaData(),
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=False),
    sa.Column("sequence", sa.Integer, nullable=False),
)
OFF = "off"
"""The state of a connection that is installed and does nothing."""
_INSTALLED_STATES = ("installed", "to upgrade", "to remove", OFF)
_PUT_ASIDE = ("sys.view", "sys.menu", "sys.action", "sys.access", "sys.cron",
              "sys.automation_rule", "mail.template")  # fmt: skip
"""What a module adds that works by being there: archived while the module is off."""
_MODEL_FIELDS = ["name", "description", "module", "modules", "table", "abstract", "transient"]
_FIELD_FIELDS = [
    "model", "name", "type", "string", "help", "module", "required", "readonly", "store",
    "index", "computed", "related", "db_column", "relation", "inverse_name", "relation_table",
    "column1", "column2", "ondelete", "groups", "selection",
]  # fmt: skip
_CATALOGUE_FIELDS = [
    "title", "summary", "description", "author", "website", "category", "license",
    "application", "auto_install", "connects",
]  # fmt: skip


class DatabaseNotInitialized(ModuleError):
    """The database has no Modora schema yet (run ``modora db init``)."""


class DatabaseOutdated(ModuleError):
    """The code of the installed modules is newer than the database: it needs tables or columns
    that ``modora module upgrade`` creates. Or it is older (:class:`DatabaseNewer`)."""

    def __init__(self, database: str, missing: Sequence[str], sequence: int) -> None:
        self.missing = tuple(missing)
        self.sequence = sequence
        shown = ", ".join(missing[:3]) + (", …" if len(missing) > 3 else "")
        super().__init__(
            f"database {database!r} is older than the installed code (missing: {shown}): "
            "run `modora module upgrade`"
        )


class DatabaseNewer(DatabaseOutdated):
    """Another server upgraded the database with newer code than this one's: it would write
    records without what the new version needs."""

    def __init__(self, database: str, newer: Sequence[str], sequence: int) -> None:
        super().__init__(database, (), sequence)
        self.args = (
            f"database {database!r} was upgraded by newer code ({', '.join(newer)}): update the "
            "modules of this server and start it again",
        )


@dataclass(frozen=True, slots=True)
class ModuleRow:
    """A module installed in the database."""

    name: str
    state: str
    version: str | None
    demo: bool

    @property
    def off(self) -> bool:
        return self.state == OFF


@dataclass(frozen=True, slots=True)
class UpgradePlan:
    """What an upgrade would do (:meth:`Loader.plan_upgrade`)."""

    modules: list[tuple[str, str, str]]
    """``(module, installed version, available version)``."""
    new: list[str]
    """Modules that come along (new dependencies, ``auto_install``)."""
    migrations: list[str]
    """The migration scripts that run, as ``module: version/file``."""
    creates: list[str]
    """New tables (``table``) and columns (``table.column``)."""
    drops: list[tuple[str, int]]
    """Tables and columns that go, with the number of rows or values lost with them, unless a
    migration script renames them first."""


def _count(cr: Cursor, table: str, column: str | None = None) -> int:
    source = sa.table(table, *([sa.column(column)] if column else []))
    counted = sa.func.count(source.c[column]) if column else sa.func.count()
    return int(cr.execute(sa.select(counted).select_from(source)).scalar() or 0)


def _running(rows: dict[str, ModuleRow]) -> list[str]:
    """The installed modules whose code runs."""
    return [name for name, row in rows.items() if not row.off]


def read_sequence(cr: Cursor) -> int:
    """The registry sequence of the database (bumped by every module operation)."""
    value = cr.execute(sa.select(_SIGNAL.c.sequence).where(_SIGNAL.c.id == 1)).scalar()
    return int(value or 0)


def read_signals(cr: Cursor) -> dict[int, int]:
    """Every row of ``sys_registry_signal`` in one query (1: the registry sequence, 2: the
    access stamp), kept in ``cr.signals`` for the rest of the transaction."""
    rows = cr.execute(sa.select(_SIGNAL.c.id, _SIGNAL.c.sequence)).all()
    signals = {int(row.id): int(row.sequence) for row in rows}
    cr.signals = signals
    return signals


def _bump_sequence(cr: Cursor) -> int:
    stmt = sa.update(_SIGNAL).where(_SIGNAL.c.id == 1).values(sequence=_SIGNAL.c.sequence + 1)
    cr.execute(stmt)
    if cr.rowcount == 0:
        cr.execute(sa.insert(_SIGNAL).values(id=1, sequence=1))
    return read_sequence(cr)


class Loader:
    """Module operations on one database.

    ``addons_path`` folders are searched before installed addons. ``data_dir`` is where
    registries keep runtime files, and the files of attachments unless ``storage`` says where;
    ``allow_scripts`` lets them run the scripts written in the client.
    """

    def __init__(
        self,
        database: Database | str,
        *,
        addons_path: Iterable[str | Path] = (),
        data_dir: str | Path | None = None,
        with_demo: bool = False,
        allow_scripts: bool = False,
        storage: Storage | None = None,
    ) -> None:
        self.database = Database(database) if isinstance(database, str) else database
        self.addons_path = tuple(addons_path)
        self.addons: dict[str, Addon] = discover(self.addons_path)
        self.data_dir = Path(data_dir) if data_dir is not None else None
        self.storage = storage or Storage(self.data_dir)
        self.with_demo = with_demo
        self.allow_scripts = allow_scripts

    @classmethod
    def from_config(cls, config: Config, database: Database | None = None) -> Loader:
        """A loader for the configured database, addons path, data dir and demo setting."""
        return cls(
            database or config.db_url,
            addons_path=config.addons_path,
            data_dir=config.data_dir,
            with_demo=config.with_demo,
            allow_scripts=config.allow_scripts,
            storage=config.storage(),
        )

    # ------------------------------------------------------------ state
    def is_initialized(self, cr: Cursor | None = None) -> bool:
        """Whether the database holds a Modora schema."""
        if cr is None:
            with self.database.cursor() as own:
                return self.is_initialized(own)
        return sa.inspect(cr.connection).has_table("sys_module")

    def installed(self, cr: Cursor | None = None) -> dict[str, ModuleRow]:
        """Installed modules, by name; those that are switched off too (``row.off``)."""
        if cr is None:
            with self.database.cursor() as own:
                return self.installed(own)
        if not self.is_initialized(cr):
            raise DatabaseNotInitialized(
                f"database {self.database.name!r} is not initialized (run `modora db init`)"
            )
        table = _MODULE_TABLE
        stmt = sa.select(table.c.name, table.c.state, table.c.version, table.c.demo).where(
            table.c.state.in_(_INSTALLED_STATES)
        )
        return {
            row.name: ModuleRow(row.name, row.state, row.version, bool(row.demo))
            for row in cr.execute(stmt)
        }

    def build_registry(self, names: Iterable[str]) -> Registry:
        """Compose a registry from ``names`` and their dependencies (no database access)."""
        order = resolve_order(self.addons, names)
        definitions = [definition for name in order for definition in model_definitions(name)]
        registry = Registry(self.database, definitions, modules=order, data_dir=self.data_dir,
                            storage=self.storage)  # fmt: skip
        registry.allow_scripts = self.allow_scripts
        registry.loader = self
        return registry

    def registry(self) -> Registry:
        """The registry of the modules installed in the database; :class:`DatabaseOutdated`
        when their code needs an upgrade of the database first."""
        with self.database.cursor() as cr:
            rows = self.installed(cr)
            sequence = read_sequence(cr)
            for name in rows:
                reason = self.addons[name].manifest.incompatible if name in self.addons else None
                if reason:  # it may work: only installing and upgrading refuse it
                    _logger.warning("%s", reason)
            newer = [
                f"{name} {row.version}, here {self.addons[name].manifest.version}"
                for name, row in rows.items()
                if name in self.addons and row.version
                and parse_version(row.version) > self.addons[name].manifest.version_info
            ]  # fmt: skip
            if newer:
                raise DatabaseNewer(self.database.name, newer, sequence)
            registry = self.build_registry(_running(rows))
            registry.sequence = sequence
            missing = missing_schema(registry, cr)
            if missing:
                raise DatabaseOutdated(self.database.name, missing, sequence)
            live.sync(registry, cr)
        return registry

    def stored_registry(self) -> Registry:
        """The registry of everything the database stores: also of what is switched off."""
        rows = self.installed()
        if not any(row.off for row in rows.values()):
            return self.registry()
        self.registry()  # refuses a database that is older or newer than the code
        return self.build_registry(rows)

    # ------------------------------------------------------------ operations
    def init(self, modules: Sequence[str] = (), *, with_demo: bool | None = None) -> Registry:
        """Create the Modora schema (``base``) in an empty database, then install ``modules``."""
        demo = self.with_demo if with_demo is None else with_demo
        with self.database.cursor() as cr:
            if self.is_initialized(cr):
                raise ModuleError(f"database {self.database.name!r} is already initialized")
            final = self._with_auto_install(set(resolve_order(self.addons, ["base", *modules])))
            self._check_installable(final)
            _SIGNAL.create(cr.connection, checkfirst=True)
            registry = self._apply(cr, final, install=final, update=[], rows={}, demo=demo)
        _logger.info("database %s initialized: %s", self.database.name, ", ".join(final))
        return registry

    def install(self, names: Sequence[str], *, with_demo: bool | None = None) -> Registry:
        """Install modules (and their dependencies), and switch on those that are off; returns
        the new registry."""
        demo = self.with_demo if with_demo is None else with_demo
        with self.database.cursor(immediate=True) as cr:  # it reads, then writes
            rows = self.installed(cr)
            for name in names:
                if name not in self.addons:
                    raise ModuleError(f"module {name!r} is not available (check the addons path)")
            wanted = set(resolve_order(self.addons, [*rows, *names]))
            final = self._with_auto_install(wanted)
            new = [name for name in final if name not in rows]
            needed = set(resolve_order(self.addons, [*names, *new]))
            back = [name for name, row in rows.items() if row.off and name in needed]
            if not new and not back:
                _logger.info("nothing to install: %s already installed", ", ".join(names))
                return self._current(cr, rows)
            self._check_installable(new)
            registry = self._apply(
                cr, final, install=new, update=[], rows=rows, demo=demo, switch_on=back
            )
        _logger.info("installed %s", ", ".join([*new, *back]))
        return registry

    def switch_off(self, names: Sequence[str]) -> Registry:
        """Switch connections off: nothing they do happens any more, and all they made stays.
        :meth:`install` switches them on again."""
        with self.database.cursor(immediate=True) as cr:  # it reads, then writes
            rows = self.installed(cr)
            for name in names:
                if name not in rows:
                    raise ModuleError(f"module {name!r} is not installed")
                if not self.addons[name].manifest.connects:
                    raise ModuleError(
                        f"module {name!r} is not a connection: it can only be uninstalled"
                    )
            needing = self._dependents(rows, names) - set(names)
            if needing := sorted(name for name in needing if not rows[name].off):
                raise ModuleError(f"still needed by {', '.join(needing)}")
            turned = [name for name in names if not rows[name].off]
            if not turned:
                return self._current(cr, rows)
            registry = self.build_registry(rows)
            registry.attach(cr)
            env = Environment(cr, SUPERUSER_ID, {LOADING: True}, su=True)
            self._take_back(env)
            env["sys.module"].search([("name", "in", turned)]).write(
                {"state": OFF, "off_since": Datetime.now()}
            )
            registry = self._settle(env, registry)
        _logger.info("switched off %s", ", ".join(turned))
        return registry

    def upgrade(self, names: Sequence[str] | None = None) -> Registry:
        """Upgrade installed modules (all when ``names`` is None): migrations, schema, data.
        The modules that depend on them are upgraded too: they may change the same records,
        and what they say comes last."""
        with self.database.cursor(immediate=True) as cr:  # it reads, then writes
            rows = self.installed(cr)
            targets, final, new = self._upgrade_set(rows, names)
            registry = self._apply(
                cr, final, install=new, update=targets, rows=rows, demo=self.with_demo
            )
        _logger.info("upgraded %s", ", ".join(targets))
        return registry

    def plan_upgrade(self, names: Sequence[str] | None = None) -> UpgradePlan:
        """What :meth:`upgrade` would do, found by reading only: the database is not locked and
        nothing runs."""
        with self.database.cursor() as cr:
            rows = self.installed(cr)
            targets, final, new = self._upgrade_set(rows, names)
            registry = self.build_registry(final)
            missing = missing_schema(registry, cr)
            tables, columns = self._obsolete(cr, registry)
            drops = [(name, _count(cr, name)) for name in sorted(tables)]
            drops += [
                (f"{table}.{column}", _count(cr, table, column))
                for table, lost in sorted(columns.items()) for column in lost
            ]  # fmt: skip
        modules, scripts = [], []
        for name in registry.modules:
            if name not in targets:
                continue
            addon, version = self.addons[name], rows[name].version
            modules.append((name, version or "", addon.manifest.version))
            for stage in STAGES:
                if not version:
                    break
                scripts += [
                    f"{name}: {number}/{script.name}"
                    for number, script in migration_scripts(
                        addon.path, version, addon.manifest.version, stage
                    )
                ]
        return UpgradePlan(modules, new, scripts, missing, drops)

    def _upgrade_set(
        self, rows: dict[str, ModuleRow], names: Sequence[str] | None
    ) -> tuple[list[str], list[str], list[str]]:
        """The modules to upgrade, the modules installed afterwards, and those new among them."""
        targets = list(rows) if names is None else list(names)
        for name in targets:
            if name not in rows:
                raise ModuleError(f"module {name!r} is not installed")
        targets = sorted(self._dependents(rows, targets))
        final = self._with_auto_install(set(resolve_order(self.addons, rows)))
        new = [name for name in final if name not in rows]  # dependencies added by upgrades
        self._check_compatible(rows)  # before anything changes
        self._check_installable(new)
        return targets, final, new

    def uninstall(self, names: Sequence[str]) -> Registry:
        """Uninstall modules and every installed module depending on them."""
        with self.database.cursor(immediate=True) as cr:  # it reads, then writes
            rows = self.installed(cr)
            for name in names:
                if name not in rows:
                    raise ModuleError(f"module {name!r} is not installed")
                if name == "base":
                    raise ModuleError("the base module cannot be uninstalled")
            targets = self._dependents(rows, names)
            old = self.build_registry(rows)
            old.attach(cr)
            env = Environment(cr, SUPERUSER_ID, {LOADING: True}, su=True)
            self._take_back(env)
            for name in reversed(old.modules):
                if name in targets:
                    self._hook(name, "uninstall", env)
            remaining = [name for name in old.modules if name not in targets]
            registry = self.build_registry(remaining)
            self._remove_data(env, targets, keep=set(registry.models))
            registry.attach(cr)
            env = Environment(cr, SUPERUSER_ID, {LOADING: True}, su=True)
            self._cleanup_schema(env, registry)
            registry.sync_schema(cr)
            self._reflect(env, registry)
            xids = env["sys.external_id"]
            xids.search([("model", "not in", sorted(registry.models))]).unlink()
            env["sys.module"].search([("name", "in", sorted(targets))]).write(
                {"state": "uninstalled", "version": None, "demo": False, "off_since": False}
            )
            env["sys.view"]._check_models(())  # customizations of what is gone
            registry = self._settle(env, registry)
        _logger.info("uninstalled %s", ", ".join(sorted(targets)))
        return registry

    # ------------------------------------------------------------ pipeline
    def _current(self, cr: Cursor, rows: dict[str, ModuleRow]) -> Registry:
        registry = self.build_registry(_running(rows))
        registry.sequence = read_sequence(cr)
        live.sync(registry, cr)
        return registry

    def _apply(
        self,
        cr: Cursor,
        final: Iterable[str],
        *,
        install: Iterable[str],
        update: Iterable[str],
        rows: dict[str, ModuleRow],
        demo: bool,
        switch_on: Iterable[str] = (),
    ) -> Registry:
        to_install, to_update = set(install), set(update) - set(install)
        registry = self.build_registry(final)
        registry.attach(cr)
        env = Environment(cr, SUPERUSER_ID, {LOADING: True}, su=True)
        for name in registry.modules:
            if name in to_install:
                self._hook(name, "pre_init", env)
            elif name in to_update:
                self._migrate(env, name, rows[name], "pre")
        back = sorted(switch_on)
        if back:
            fill_since(registry, cr, back, self._off_since(cr, back))
        registry.sync_schema(cr)
        if "base" in to_install:
            self._bootstrap(env)
        self._cleanup_schema(env, registry)
        live.sync(registry, cr)  # views and data files may name custom fields
        self._reflect(env, registry)
        self._sync_catalogue(env)
        modules = env["sys.module"]
        self._take_back(env)
        if back:
            modules.search([("name", "in", back)]).write({"state": "installed", "off_since": False})
        for name in registry.modules:
            if name not in to_install and name not in to_update:
                continue
            manifest = self.addons[name].manifest
            with_demo = demo if name in to_install else rows[name].demo
            files = manifest.files("data") + (manifest.files("demo") if with_demo else [])
            mode = "init" if name in to_install else "update"
            views = view_records(env, name) if "sys.view" in registry else []
            if "sys.action" in registry:
                from modora.report import report_records

                views += report_records(env, name)
            loader = load_files(env, name, files, mode, views)
            if mode == "update":
                loader.remove_obsolete()
            self._load_translations(env, name)
            modules.search([("name", "=", name)]).write(
                {
                    "state": OFF if name in rows and rows[name].off else "installed",
                    "version": manifest.version,
                    "demo": with_demo,
                }
            )
            if name in to_install:
                self._hook(name, "post_init", env)
            else:
                self._migrate(env, name, rows[name], "post")
        for name in registry.modules:
            if name in to_update:
                self._migrate(env, name, rows[name], "end")
        changed = to_install | to_update
        view_models = {v.model for v in registry.views.values() if v.module in changed}
        env["sys.view"]._check_models(view_models, changed)
        for name in back:
            self._hook(name, "switched_on", env)
        return self._settle(env, registry)

    def _settle(self, env: Environment, registry: Registry) -> Registry:
        """End an operation done with ``registry``, that of every installed module: puts aside
        what the modules that are off added, and returns the registry that runs."""
        cr = env.cr
        env.flush_all()
        rows = self.installed(cr)
        off = {name for name, row in rows.items() if row.off}
        if off:
            for module in env["sys.module"].search([("name", "in", sorted(off))]):
                module.aside = self._put_aside(env, module.name)
            env.flush_all()
            running = self.build_registry(_running(rows))
            relax_columns(registry, running, cr)
            registry = running
            registry.attach(cr)
            env = Environment(cr, SUPERUSER_ID, {LOADING: True}, su=True)
            env["sys.view"]._check_models(())  # customizations of what is off
        registry.sequence = _bump_sequence(cr)
        live.sync(registry, cr)
        return registry

    @staticmethod
    def _put_aside(env: Environment, module: str) -> dict[str, list[int]]:
        """Archive what ``module`` added to the interface; returns what was active."""
        rows = env["sys.external_id"].search_read(
            [("module", "=", module), ("model", "in", list(_PUT_ASIDE))], ["model", "res_id"]
        )
        by_model: dict[str, list[int]] = defaultdict(list)
        for row in rows:
            by_model[row["model"]].append(row["res_id"])
        aside = {}
        for model, ids in by_model.items():
            active = env[model].search([("id", "in", ids), ("active", "=", True)])
            if active:
                active.write({"active": False})
                aside[model] = active.ids
        return aside

    @staticmethod
    def _take_back(env: Environment) -> None:
        """Make active again what was put aside, for an operation on all installed modules."""
        for module in env["sys.module"].search([("aside", "!=", False)]):
            # 0.4.0 left the JSON value ``false`` behind, which is not an empty field
            for model, ids in (module.aside or {}).items():
                env[model].browse(ids).exists().write({"active": True})
            module.aside = None
        env.flush_all()

    @staticmethod
    def _off_since(cr: Cursor, names: Sequence[str]) -> Any:
        """When the first of the modules ``names`` was switched off."""
        table = sa.table("sys_module", sa.column("name"), sa.column("off_since", sa.DateTime))
        stmt = sa.select(sa.func.min(table.c.off_since)).where(table.c.name.in_(names))
        return cr.execute(stmt).scalar()

    def _load_translations(self, env: Environment, name: str) -> None:
        """Copy the module's data translations for the active languages."""
        if "sys.lang" not in env.registry:
            return
        from modora.tools.i18n import SOURCE_LANG

        langs = env["sys.lang"].search([("active", "=", True), ("code", "!=", SOURCE_LANG)])
        if langs:
            langs._load_translations([name])

    def _with_auto_install(self, chosen: set[str]) -> list[str]:
        """``chosen`` plus the auto-install modules it triggers, dependencies first."""
        chosen = set(chosen)
        changed = True
        while changed:
            changed = False
            for name, addon in self.addons.items():
                manifest = addon.manifest
                if name in chosen or not manifest.installable or not manifest.auto_install:
                    continue
                trigger = (
                    set(manifest.depends)
                    if manifest.auto_install is True
                    else set(manifest.auto_install)
                )
                if trigger <= chosen:
                    chosen.update(resolve_order(self.addons, [name]))
                    changed = True
        return resolve_order(self.addons, chosen)

    def _check_installable(self, names: Iterable[str]) -> None:
        names = list(names)
        for name in names:
            if not self.addons[name].manifest.installable:
                raise ModuleError(f"module {name!r} is not installable")
        self._check_compatible(names)

    def _check_compatible(self, names: Iterable[str]) -> None:
        """Refuse modules made for other versions of Modora (the manifest's ``modora`` key)."""
        reasons = [self.addons[name].manifest.incompatible for name in names]
        if any(reasons):
            raise ModuleError("; ".join(filter(None, reasons)))

    def _dependents(self, rows: dict[str, ModuleRow], names: Iterable[str]) -> set[str]:
        targets = set(names)
        changed = True
        while changed:
            changed = False
            for name in rows:
                addon = self.addons.get(name)
                if name in targets or addon is None:
                    continue
                if targets & set(addon.manifest.depends):
                    targets.add(name)
                    changed = True
        return targets

    def _hook(self, name: str, key: str, env: Environment) -> None:
        function_name = getattr(self.addons[name].manifest, key)
        if not function_name:
            return
        package = import_addon(name)
        function = getattr(package, function_name, None)
        if not callable(function):
            raise ModuleError(
                f"module {name}: {key} hook {function_name!r} is not a function of "
                f"modora.addons.{name}"
            )
        _logger.info("module %s: running %s hook %s", name, key, function_name)
        function(env)

    def _migrate(self, env: Environment, name: str, row: ModuleRow, stage: Any) -> None:
        addon = self.addons[name]
        if not row.version:
            return
        scripts = migration_scripts(addon.path, row.version, addon.manifest.version, stage)
        run_scripts(env, name, scripts, row.version)

    def _bootstrap(self, env: Environment) -> None:
        """Create the root user (id 1) that owns everything created during installation."""
        users = env["auth.user"]
        table = users._sa_table
        if env.cr.execute(sa.select(table.c.id).where(table.c.id == SUPERUSER_ID)).first():
            return
        now = Datetime.now()
        env.cr.execute(
            sa.insert(table).values(
                id=SUPERUSER_ID, name="System", login="__system__", active=False,
                create_uid=SUPERUSER_ID, write_uid=SUPERUSER_ID, create_date=now, write_date=now,
            )
        )  # fmt: skip
        sync_id_sequence(env.cr, table)
        env["sys.external_id"].create(
            {"module": "base", "name": "user_root", "model": "auth.user",
             "res_id": SUPERUSER_ID, "noupdate": True}
        )  # fmt: skip

    # ------------------------------------------------------------ reflection
    def _reflect(self, env: Environment, registry: Registry) -> None:
        """Make sys.model and sys.model.field match the registry."""
        model_rows = {row["name"]: row for row in env["sys.model"].search_read([], _MODEL_FIELDS)}
        wanted: dict[str, dict[str, Any]] = {}
        for name, cls in registry.models.items():
            owners = [d.__dict__.get("_module") or module_of(d) for d in cls._definitions]
            wanted[name] = {
                "name": name,
                "description": cls._description or None,
                "module": cls._module,
                "modules": ",".join(dict.fromkeys(m for m in owners if m)) or None,
                "table": None if cls._abstract or cls._virtual else cls._table,
                "abstract": cls._abstract,
                "transient": cls._transient,
            }
        model_ids = self._sync_rows(env["sys.model"], model_rows, wanted)
        field_rows = {
            (row["model"], row["name"]): row
            for row in env["sys.model.field"].search_read([], _FIELD_FIELDS)
        }
        wanted_fields: dict[tuple[str, str], dict[str, Any]] = {}
        for model_name, cls in registry.models.items():
            for name, field in cls._fields.items():
                selection = getattr(field, "selection", None)
                wanted_fields[(model_name, name)] = {
                    "model_id": model_ids[model_name],
                    "model": model_name,
                    "name": name,
                    "type": field.type,
                    "string": field.string,
                    "help": field.help,
                    "module": field.module,
                    "required": bool(field.required),
                    "readonly": bool(field.readonly),
                    "store": bool(field.store),
                    "index": bool(field.index),
                    "computed": bool(field.compute)
                    and not field.related
                    and not getattr(field, "attachment", False),
                    "related": field.related or None,
                    "db_column": bool(field.column) and not cls._abstract,
                    "relation": field.comodel_name if field.relational else None,
                    "inverse_name": field.inverse_name or None,
                    "relation_table": field.relation or None,
                    "column1": field.column1 or None,
                    "column2": field.column2 or None,
                    "ondelete": field.ondelete or None,
                    "groups": field.groups or None,
                    "selection": [list(item) for item in selection]
                    if isinstance(selection, list)
                    else None,
                }
        self._sync_rows(env["sys.model.field"], field_rows, wanted_fields, ignore=("model_id",))
        if "sys.custom_field" in registry:
            env["sys.custom_field"]._link_models()

    @staticmethod
    def _sync_rows(
        model: Any,
        current: dict[Any, dict[str, Any]],
        wanted: dict[Any, dict[str, Any]],
        ignore: Sequence[str] = (),
    ) -> dict[Any, int]:
        """Create, update and delete rows of ``model`` so ``current`` becomes ``wanted``."""
        ids: dict[Any, int] = {}
        to_create = [key for key in wanted if key not in current]
        for key, values in wanted.items():
            row = current.get(key)
            if row is None:
                continue
            ids[key] = row["id"]
            changed = {
                name: value
                for name, value in values.items()
                if name not in ignore and row.get(name) != value
            }
            if changed:
                model.browse(row["id"]).write(changed)
        removed = [row["id"] for key, row in current.items() if key not in wanted]
        if removed:
            model.browse(removed).unlink()
        if to_create:
            created = model.create([wanted[key] for key in to_create])
            ids.update(zip(to_create, created._ids, strict=True))
        return ids

    def _obsolete(self, cr: Cursor, registry: Registry) -> tuple[list[str], dict[str, list[str]]]:
        """The tables and the columns recorded in sys.model(.field) that the registry lost and
        the database still has."""
        live_tables = set(registry.metadata.tables)
        inspector = sa.inspect(cr.connection)
        existing = set(inspector.get_table_names())

        def rows(table: str, names: Sequence[str]) -> Any:
            present = {column["name"] for column in inspector.get_columns(table)}
            columns = [
                sa.column(name) if name in present else sa.null().label(name) for name in names
            ]  # a database about to be upgraded may lack some
            return cr.execute(sa.select(*columns).select_from(sa.table(table))).mappings()

        tables: dict[str, None] = {}
        for row in rows("sys_model", ["name", "table", "abstract"]):
            if row["table"] and not row["abstract"] and row["table"] not in live_tables:
                tables[row["table"]] = None
        columns: dict[str, list[str]] = defaultdict(list)
        names = ["model", "name", "type", "db_column", "relation_table"]
        for row in rows("sys_model_field", names):
            relation = row["relation_table"]
            if row["type"] == "many2many" and relation and relation not in live_tables:
                tables[relation] = None
            cls = registry.models.get(row["model"])
            if not row["db_column"] or cls is None or cls._abstract:
                continue
            field = cls._fields.get(row["name"])
            if field is None or not field.column:
                columns[cls._table].append(row["name"])
        found: dict[str, list[str]] = {}
        for table, lost in columns.items():
            if table in existing and table not in tables:
                present = {column["name"] for column in inspector.get_columns(table)}
                if kept := [name for name in lost if name in present]:
                    found[table] = kept
        return [name for name in tables if name in existing], found

    def _cleanup_schema(self, env: Environment, registry: Registry) -> list[str]:
        """Drop the tables and columns recorded in sys.model(.field) that the registry lost."""
        env.flush_all()
        tables, columns = self._obsolete(env.cr, registry)
        statements: list[str] = []
        for table, names in columns.items():
            statements += drop_columns(env.cr, table, names)
            sync_search(env.cr, [registry.metadata.tables[table]])
        if tables:
            if env.cr.dialect == "sqlite":  # dropped tables may reference each other
                env.cr.execute(sa.text("PRAGMA defer_foreign_keys = ON"))
            statements += drop_tables(env.cr, tables)
        if statements:
            sync_guards(env.cr, registry.metadata.tables.values())
            _logger.info("dropped obsolete schema: %s", "; ".join(statements))
        return statements

    def _sync_catalogue(self, env: Environment) -> None:
        """One sys.module row per available addon, with the manifest's metadata."""
        modules = env["sys.module"]
        rows = {row["name"]: row for row in modules.search_read([], ["name", *_CATALOGUE_FIELDS])}
        dependencies: dict[int, list[str]] = defaultdict(list)
        for row in env["sys.module.dependency"].search_read([], ["module_id", "name"]):
            dependencies[row["module_id"]].append(row["name"])
        to_create = []
        for name, addon in self.addons.items():
            manifest = addon.manifest
            values: dict[str, Any] = {
                "title": manifest.title,
                "summary": manifest.summary or None,
                "description": manifest.description or None,
                "author": manifest.author or None,
                "website": manifest.website or None,
                "category": manifest.category or None,
                "license": manifest.license or None,
                "application": manifest.application,
                "auto_install": bool(manifest.auto_install),
                "connects": manifest.connects or None,
            }
            depends = list(manifest.depends)
            row = rows.get(name)
            if row is None:
                to_create.append(
                    {"name": name, "state": "uninstalled", **values,
                     "dependency_ids": [("create", 0, {"name": dep}) for dep in depends]}
                )  # fmt: skip
                continue
            changed = {key: value for key, value in values.items() if row.get(key) != value}
            if sorted(dependencies.get(row["id"], [])) != sorted(depends):
                changed["dependency_ids"] = [("clear",)] + [
                    ("create", 0, {"name": dep}) for dep in depends
                ]
            if changed:
                modules.browse(row["id"]).write(changed)
        if to_create:
            modules.create(to_create)

    def _remove_data(self, env: Environment, modules: set[str], keep: set[str]) -> None:
        """Delete the records the ``modules`` created through data files, then their ids."""
        xids = env["sys.external_id"]
        rows = xids.search_read(
            [("module", "in", sorted(modules))], ["model", "res_id"], order="id desc"
        )
        by_model: dict[str, list[int]] = defaultdict(list)
        for row in rows:
            if row["model"] in keep:
                by_model[row["model"]].append(row["res_id"])
        for model_name, ids in by_model.items():
            try:
                with env.cr.savepoint():
                    env[model_name].with_context(active_test=False).browse(ids).exists().unlink()
            except Exception as exc:
                _logger.warning("could not delete %s records %s: %s", model_name, ids, exc)
        xids.browse([row["id"] for row in rows]).unlink()
