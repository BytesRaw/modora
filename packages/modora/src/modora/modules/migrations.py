# SPDX-License-Identifier: Apache-2.0
"""Migration scripts run when a module is upgraded.

An addon keeps them in ``migrations/<version>/``, one folder per version that needs them::

    migrations/0.2.0/pre_rename_column.py    # before the schema sync (use SQL: env.cr)
    migrations/0.2.0/post_fill_values.py     # after the schema sync and the data files
    migrations/0.2.0/end_cleanup.py          # after every upgraded module ran its post scripts

Each script defines ``migrate(env, version)``, where ``version`` is the version installed
before the upgrade. Upgrading from ``A`` to ``B`` runs the folders with ``A < version <= B``,
oldest first, and the scripts of a folder in file-name order.
"""

from __future__ import annotations

import logging
import runpy
from pathlib import Path
from typing import Any, Literal

from modora.modules.manifest import parse_version

__all__ = ["STAGES", "Stage", "migration_scripts", "run_scripts"]

Stage = Literal["pre", "post", "end"]
STAGES: tuple[Stage, ...] = ("pre", "post", "end")
_logger = logging.getLogger(__name__)


def _key(version: str) -> tuple[int, ...]:
    parts = parse_version(version)
    return parts + (0,) * (4 - len(parts))


def migration_scripts(
    addon_path: Path, installed: str, target: str, stage: Stage
) -> list[tuple[str, Path]]:
    """``(version, script)`` pairs of ``stage`` to run when upgrading ``installed`` → ``target``."""
    root = addon_path / "migrations"
    if not root.is_dir():
        return []
    low, high = _key(installed), _key(target)
    folders: list[tuple[tuple[int, ...], str, Path]] = []
    for folder in root.iterdir():
        if not folder.is_dir():
            continue
        try:
            key = _key(folder.name)
        except ValueError:
            _logger.warning("ignoring migrations folder %s: not a version", folder)
            continue
        if low < key <= high:
            folders.append((key, folder.name, folder))
    scripts: list[tuple[str, Path]] = []
    for _order, version, folder in sorted(folders):
        scripts.extend((version, script) for script in sorted(folder.glob(f"{stage}_*.py")))
    return scripts


def run_scripts(env: Any, module: str, scripts: list[tuple[str, Path]], installed: str) -> None:
    """Run migration ``scripts`` of ``module``; each gets ``migrate(env, installed)``."""
    for version, script in scripts:
        namespace = runpy.run_path(str(script), run_name=f"modora.addons.{module}.migrations")
        migrate = namespace.get("migrate")
        if not callable(migrate):
            raise RuntimeError(f"{script}: a migration script must define migrate(env, version)")
        _logger.info("module %s: running migration %s/%s", module, version, script.name)
        migrate(env, installed)
