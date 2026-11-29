# SPDX-License-Identifier: Apache-2.0
"""Build hook of the ``modora`` wheel and sdist: the web client must be in them.

In a source checkout, the client is built from ``frontend/`` when it is missing or older than
its sources (``modora.cli.webclient``, loaded by path since ``modora`` is not importable here).
Without ``frontend/`` (a wheel built from the sdist) the bundle must already be present. An
editable install (``uv sync``) skips the hook: ``modora run`` builds the client on demand.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


def _load_webclient(root: Path) -> ModuleType:
    path = root / "src" / "modora" / "cli" / "webclient.py"
    spec = importlib.util.spec_from_file_location("_modora_webclient", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look the module up while defining classes
    spec.loader.exec_module(module)
    return module


class WebClientBuildHook(BuildHookInterface):  # type: ignore[type-arg]
    """Builds or checks ``src/modora/addons/web/static/dist`` before the files are collected."""

    PLUGIN_NAME = "custom"

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        if self.target_name == "wheel" and version == "editable":
            return
        root = Path(self.root)
        webclient = _load_webclient(root)
        dist = root / "src" / "modora" / "addons" / "web" / "static" / "dist"
        frontend = root.parents[1] / "frontend"
        if not webclient.is_frontend(frontend):
            if not (dist / "index.html").is_file():
                raise RuntimeError(
                    f"the web client bundle is missing ({dist}) and there is no frontend/ "
                    "folder to build it from"
                )
            return
        # The build environment is isolated: also look for Node.js in the project's venv.
        venvs = [root.parents[1] / ".venv"]
        venvs += [Path(os.environ[name]) for name in ("UV_PROJECT_ENVIRONMENT", "VIRTUAL_ENV")
                  if os.environ.get(name)]  # fmt: skip
        try:
            webclient.ensure_built(frontend, dist, venvs=venvs, echo=self.app.display_info)
        except webclient.BuildError as exc:
            if (dist / "index.html").is_file():
                self.app.display_warning(f"web client may be out of date: {exc}")
            else:
                raise RuntimeError(f"cannot build the web client: {exc}") from None
