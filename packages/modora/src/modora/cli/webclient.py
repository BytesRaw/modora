# SPDX-License-Identifier: Apache-2.0
"""Build the web client of a source checkout: ``frontend/`` into ``web/static/dist``.

Installed wheels ship the built client, so this only matters in a source checkout, where
``modora run`` and ``modora web build`` call :func:`ensure_built`, and for the wheel and sdist
build hook (``packages/modora/hatch_build.py``), which loads this file by path. It therefore
imports nothing from ``modora`` and only the standard library.

The build runs ``pnpm install --frozen-lockfile`` then ``pnpm build`` with the first of:

1. ``pnpm`` and ``node`` on ``PATH``;
2. the Node.js of the ``nodejs-wheel-binaries`` package (installed by ``uv sync``, the ``web``
   dependency group), running the pnpm version that ``frontend/package.json`` names through
   its ``npx``;
3. ``node`` and ``npx`` on ``PATH``, the same way.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

PACKAGE_DIR = Path(__file__).resolve().parents[1]
"""The ``modora`` package folder (``src/modora`` in a checkout)."""

DIST = PACKAGE_DIR / "addons" / "web" / "static" / "dist"
"""Where the client is built (``frontend/apps/web/vite.config.ts``) and served from."""

_FRONTEND_NAME = "modora-frontend"
# Top-level files and folders of frontend/ the bundle is built from (not tests or e2e).
_SOURCE_FILES = ("package.json", "pnpm-lock.yaml", "pnpm-workspace.yaml", "tsconfig.json")
_SOURCE_DIRS = ("apps", "packages")
_SKIPPED_DIRS = frozenset({"node_modules", "dist", ".vite", "test", "tests"})

State = Literal["missing", "stale", "fresh"]


class BuildError(RuntimeError):
    """The web client could not be built."""


def is_frontend(folder: Path) -> bool:
    """Whether ``folder`` is Modora's ``frontend/`` pnpm workspace."""
    try:
        manifest = json.loads((folder / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(manifest, dict) and manifest.get("name") == _FRONTEND_NAME


def checkout_frontend(package_dir: Path = PACKAGE_DIR) -> Path | None:
    """The ``frontend/`` folder of the source checkout ``package_dir`` belongs to, if any.

    ``package_dir`` is ``<repo>/packages/modora/src/modora`` in a checkout; an installed
    package has no ``frontend/`` next to it.
    """
    parents = package_dir.parents
    if len(parents) < 4:
        return None
    folder = parents[3] / "frontend"
    return folder if is_frontend(folder) else None


def _changed_since(frontend: Path, stamp: float) -> bool:
    """Whether a source file of ``frontend`` was modified after ``stamp``."""
    for name in _SOURCE_FILES:
        path = frontend / name
        if path.is_file() and path.stat().st_mtime > stamp:
            return True
    for name in _SOURCE_DIRS:
        for top, dirs, files in os.walk(frontend / name):
            dirs[:] = [d for d in dirs if d not in _SKIPPED_DIRS]
            for file in files:
                if (Path(top) / file).stat().st_mtime > stamp:
                    return True
    return False


def state(frontend: Path, dist: Path = DIST) -> State:
    """``missing`` (never built), ``stale`` (sources changed since) or ``fresh``."""
    index = dist / "index.html"
    if not index.is_file():
        return "missing"
    return "stale" if _changed_since(frontend, index.stat().st_mtime) else "fresh"


@dataclass(frozen=True)
class Toolchain:
    """How to run pnpm: the command, and folders to put first on ``PATH`` (its ``node``)."""

    pnpm: tuple[str, ...]
    path: tuple[str, ...] = ()
    description: str = ""

    def environ(self) -> dict[str, str]:
        """The environment of the build commands."""
        env = dict(os.environ)
        if self.path:
            env["PATH"] = os.pathsep.join([*self.path, env.get("PATH", "")])
        return env


def pnpm_spec(frontend: Path) -> str:
    """The pnpm version ``frontend/package.json`` asks for (``pnpm@12.23.0``), for npx."""
    try:
        manifest = json.loads((frontend / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "pnpm"
    spec = manifest.get("packageManager") if isinstance(manifest, dict) else None
    if isinstance(spec, str) and spec.startswith("pnpm@"):
        return spec.split("+", 1)[0]
    return "pnpm"


def _installed_node_wheel() -> Path | None:
    """The folder of the importable ``nodejs_wheel`` package, if it is installed."""
    spec = importlib.util.find_spec("nodejs_wheel")
    return Path(spec.origin).parent if spec is not None and spec.origin else None


def _node_wheel_roots(venvs: Iterable[Path]) -> list[Path]:
    """Folders of the ``nodejs_wheel`` package: the importable one, then in ``venvs``."""
    installed = _installed_node_wheel()
    roots: list[Path] = [installed] if installed else []
    for venv in venvs:
        roots += sorted(venv.glob("lib/python3*/site-packages/nodejs_wheel"))
        roots += sorted(venv.glob("Lib/site-packages/nodejs_wheel"))
    return roots


def _wheel_toolchain(root: Path, spec: str) -> Toolchain | None:
    windows = os.name == "nt"
    node = root / "node.exe" if windows else root / "bin" / "node"
    npm = root / "node_modules" / "npm" if windows else root / "lib" / "node_modules" / "npm"
    npx = npm / "bin" / "npx-cli.js"
    if not (node.is_file() and npx.is_file()):
        return None
    return Toolchain(
        (str(node), str(npx), "--yes", spec),
        (str(node.parent),),
        f"Node.js from nodejs-wheel-binaries ({root})",
    )


def find_toolchain(frontend: Path, venvs: Iterable[Path] = ()) -> Toolchain | None:
    """The first available way to run pnpm (see the module docstring), or ``None``."""
    pnpm, node = shutil.which("pnpm"), shutil.which("node")
    if pnpm and node:
        return Toolchain((pnpm,), (), f"pnpm on PATH ({pnpm})")
    spec = pnpm_spec(frontend)
    for root in _node_wheel_roots(venvs):
        toolchain = _wheel_toolchain(root, spec)
        if toolchain is not None:
            return toolchain
    npx = shutil.which("npx")
    if node and npx:
        return Toolchain((npx, "--yes", spec), (), f"npx on PATH ({npx})")
    return None


NO_TOOLCHAIN = (
    "no Node.js found to build the web client: run `uv sync` (it installs Node.js from the "
    "nodejs-wheel-binaries package) or install Node.js 22+ and pnpm"
)


def build(frontend: Path, toolchain: Toolchain, echo: Callable[[str], None] = print) -> None:
    """Run ``pnpm install --frozen-lockfile`` and ``pnpm build`` in ``frontend``."""
    env = toolchain.environ()
    for args in (("install", "--frozen-lockfile"), ("build",)):
        echo(f"web client: pnpm {' '.join(args)}")
        try:
            subprocess.run([*toolchain.pnpm, *args], cwd=frontend, env=env, check=True)
        except subprocess.CalledProcessError as exc:
            raise BuildError(f"`pnpm {' '.join(args)}` failed (exit {exc.returncode})") from None
        except OSError as exc:
            raise BuildError(f"cannot run pnpm: {exc}") from None


def ensure_built(
    frontend: Path,
    dist: Path = DIST,
    *,
    force: bool = False,
    venvs: Iterable[Path] = (),
    echo: Callable[[str], None] = print,
) -> bool:
    """Build the client when it is missing or older than its sources (always with
    ``force``). Returns whether it built; raises :class:`BuildError` on failure."""
    current = state(frontend, dist)
    if current == "fresh" and not force:
        return False
    toolchain = find_toolchain(frontend, venvs)
    if toolchain is None:
        raise BuildError(NO_TOOLCHAIN)
    reason = "forced" if force and current == "fresh" else current
    echo(f"web client: building ({reason}) with {toolchain.description}")
    build(frontend, toolchain, echo)
    if not (dist / "index.html").is_file():
        raise BuildError(f"the build did not write {dist / 'index.html'}")
    return True
