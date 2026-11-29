# SPDX-License-Identifier: Apache-2.0
"""Building the web client of a source checkout (``modora.cli.webclient``), ``modora web
build`` and the build before ``modora run``. A small Python script stands in for pnpm."""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path

import pytest

from modora.cli import webclient
from modora.cli.webclient import BuildError, Toolchain, checkout_frontend, ensure_built, state

# A stand-in for pnpm: logs its arguments and writes dist/index.html on `build`
# (the dist folder is passed in the environment).
FAKE_PNPM = """\
import os, sys
from pathlib import Path
with open("pnpm.log", "a") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")
if os.environ.get("FAKE_PNPM_FAIL") == sys.argv[1]:
    sys.exit(3)
if sys.argv[1] == "build":
    dist = Path(os.environ["FAKE_PNPM_DIST"])
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "index.html").write_text("<!doctype html>")
"""


def _frontend(folder: Path, name: str = "modora-frontend") -> Path:
    (folder / "apps" / "web" / "src").mkdir(parents=True)
    (folder / "apps" / "web" / "node_modules").mkdir()
    manifest = {"name": name, "packageManager": "pnpm@12.23.0+sha512.abc"}
    (folder / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
    (folder / "apps" / "web" / "src" / "main.tsx").write_text("export {};", encoding="utf-8")
    return folder


def _age(path: Path, seconds: float) -> None:
    stamp = time.time() - seconds
    os.utime(path, (stamp, stamp))


@pytest.fixture
def fake_pnpm(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Toolchain:
    script = tmp_path / "fake_pnpm.py"
    script.write_text(FAKE_PNPM, encoding="utf-8")
    monkeypatch.setenv("FAKE_PNPM_DIST", str(tmp_path / "dist"))
    return Toolchain((sys.executable, str(script)), (), "fake pnpm")


def test_checkout_frontend(tmp_path: Path):
    package = tmp_path / "repo" / "packages" / "modora" / "src" / "modora"
    package.mkdir(parents=True)
    assert checkout_frontend(package) is None
    frontend = _frontend(tmp_path / "repo" / "frontend")
    assert checkout_frontend(package) == frontend
    (frontend / "package.json").write_text('{"name": "other"}', encoding="utf-8")
    assert checkout_frontend(package) is None  # someone else's frontend/
    (frontend / "package.json").write_text("not json", encoding="utf-8")
    assert checkout_frontend(package) is None


def test_this_checkout_has_a_frontend():
    assert checkout_frontend() == webclient.PACKAGE_DIR.parents[3] / "frontend"


def test_state(tmp_path: Path):
    frontend, dist = _frontend(tmp_path / "frontend"), tmp_path / "dist"
    assert state(frontend, dist) == "missing"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html>", encoding="utf-8")
    for path in [frontend / "package.json", *frontend.rglob("*")]:
        _age(path, 60)
    assert state(frontend, dist) == "fresh"
    (frontend / "apps" / "web" / "node_modules" / "dep.js").write_text("", encoding="utf-8")
    assert state(frontend, dist) == "fresh"  # installed packages are not sources
    (frontend / "apps" / "web" / "src" / "main.tsx").write_text("export {}", encoding="utf-8")
    assert state(frontend, dist) == "stale"
    _age(frontend / "apps" / "web" / "src" / "main.tsx", 60)
    (frontend / "package.json").touch()
    assert state(frontend, dist) == "stale"


def test_pnpm_spec(tmp_path: Path):
    frontend = _frontend(tmp_path / "frontend")
    assert webclient.pnpm_spec(frontend) == "pnpm@12.23.0"
    assert webclient.pnpm_spec(tmp_path) == "pnpm"


def _node_wheel(root: Path) -> Path:
    """A fake ``nodejs_wheel`` package folder laid out as on this OS."""
    if os.name == "nt":
        node, npm = root / "node.exe", root / "node_modules" / "npm"
    else:
        node, npm = root / "bin" / "node", root / "lib" / "node_modules" / "npm"
    for path in (node, npm / "bin" / "npx-cli.js"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    return node


def test_find_toolchain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    frontend = _frontend(tmp_path / "frontend")
    found: dict[str, str] = {}
    monkeypatch.setattr(shutil, "which", found.get)
    monkeypatch.setattr(webclient, "_installed_node_wheel", lambda: None)
    assert webclient.find_toolchain(frontend) is None

    found.update(node="/usr/bin/node", npx="/usr/bin/npx")
    assert webclient.find_toolchain(frontend) == Toolchain(
        ("/usr/bin/npx", "--yes", "pnpm@12.23.0"), (), "npx on PATH (/usr/bin/npx)"
    )

    venv = tmp_path / "venv"
    site = venv / ("Lib" if os.name == "nt" else "lib/python3.14") / "site-packages"
    node = _node_wheel(site / "nodejs_wheel")
    toolchain = webclient.find_toolchain(frontend, [venv])
    assert toolchain is not None  # the wheel's Node.js comes before a system one
    assert toolchain.pnpm[0] == str(node)
    assert toolchain.pnpm[1].endswith("npx-cli.js")
    assert toolchain.pnpm[2:] == ("--yes", "pnpm@12.23.0")
    assert toolchain.path == (str(node.parent),)
    assert toolchain.environ()["PATH"].startswith(str(node.parent) + os.pathsep)

    monkeypatch.setattr(webclient, "_installed_node_wheel", lambda: site / "nodejs_wheel")
    assert webclient.find_toolchain(frontend) == toolchain  # importable: no venv needed

    found["pnpm"] = "/usr/bin/pnpm"
    assert webclient.find_toolchain(frontend) == Toolchain(
        ("/usr/bin/pnpm",), (), "pnpm on PATH (/usr/bin/pnpm)"
    )


def test_ensure_built(tmp_path: Path, fake_pnpm: Toolchain, monkeypatch: pytest.MonkeyPatch):
    frontend, dist = _frontend(tmp_path / "frontend"), tmp_path / "dist"
    monkeypatch.setattr(webclient, "find_toolchain", lambda frontend, venvs=(): fake_pnpm)
    messages: list[str] = []
    assert ensure_built(frontend, dist, echo=messages.append)
    assert (dist / "index.html").is_file()
    log = frontend / "pnpm.log"
    assert log.read_text().splitlines() == ["install --frozen-lockfile", "build"]
    assert messages[0] == "web client: building (missing) with fake pnpm"

    assert not ensure_built(frontend, dist, echo=messages.append)  # fresh: nothing to do
    assert ensure_built(frontend, dist, force=True, echo=messages.append)
    assert messages[-3] == "web client: building (forced) with fake pnpm"
    assert len(log.read_text().splitlines()) == 4

    monkeypatch.setenv("FAKE_PNPM_FAIL", "build")
    with pytest.raises(BuildError, match=r"`pnpm build` failed \(exit 3\)"):
        ensure_built(frontend, dist, force=True, echo=messages.append)

    monkeypatch.setattr(webclient, "find_toolchain", lambda frontend, venvs=(): None)
    with pytest.raises(BuildError, match=r"no Node\.js found"):
        ensure_built(frontend, tmp_path / "other", echo=messages.append)


def test_ensure_built_checks_the_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    frontend = _frontend(tmp_path / "frontend")
    toolchain = Toolchain((sys.executable, "-c", "pass"), (), "no-op")
    monkeypatch.setattr(webclient, "find_toolchain", lambda frontend, venvs=(): toolchain)
    with pytest.raises(BuildError, match="did not write"):
        ensure_built(frontend, tmp_path / "dist", echo=lambda message: None)
    missing = Toolchain((str(tmp_path / "no-such-pnpm"),), (), "missing")
    monkeypatch.setattr(webclient, "find_toolchain", lambda frontend, venvs=(): missing)
    with pytest.raises(BuildError, match="cannot run pnpm"):
        ensure_built(frontend, tmp_path / "dist", echo=lambda message: None)


# ---------------------------------------------------------------- the commands


@pytest.fixture
def builds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """Calls of ``ensure_built`` in a checkout whose frontend/ is in ``tmp_path``."""
    calls: list[dict] = []
    frontend = _frontend(tmp_path / "frontend")
    monkeypatch.setattr(webclient, "checkout_frontend", lambda package_dir=None: frontend)

    def fake(frontend: Path, **kwargs) -> bool:
        calls.append(kwargs)
        kwargs["echo"]("web client: building (missing) with fake pnpm")
        if os.environ.get("FAKE_BUILD_ERROR"):
            raise BuildError("no Node.js found")
        return True

    monkeypatch.setattr(webclient, "ensure_built", fake)
    return calls


def test_web_build_command(cli, builds, monkeypatch: pytest.MonkeyPatch):
    result = cli("web", "build")
    assert "web client built in" in result.output
    assert builds[-1]["force"] is False
    cli("web", "build", "--force")
    assert builds[-1]["force"] is True
    monkeypatch.setenv("FAKE_BUILD_ERROR", "1")
    result = cli("web", "build", ok=False)
    assert result.exit_code == 1
    assert "error: no Node.js found" in result.output
    monkeypatch.setattr(webclient, "checkout_frontend", lambda package_dir=None: None)
    result = cli("web", "build", ok=False)
    assert result.exit_code == 1
    assert "not a source checkout" in result.output


def test_run_builds_the_web_client_first(cli, db_urls, builds, monkeypatch: pytest.MonkeyPatch):
    import modora.http.serve

    served: list[object] = []
    monkeypatch.setattr(modora.http.serve, "serve", lambda config, server: served.append(config))
    url = db_urls("web")
    cli("db", "init", "-d", url, "--admin-password", "admin")

    result = cli("run", "-d", url)
    assert "web client: building (missing)" in result.output
    assert builds[-1]["force"] is False
    assert len(served) == 1

    cli("run", "-d", url, "--no-build")
    assert len(builds) == 1
    assert len(served) == 2

    cli("run", "-d", url, "--build")
    assert builds[-1]["force"] is True

    monkeypatch.setenv("FAKE_BUILD_ERROR", "1")
    result = cli("run", "-d", url)  # a failed automatic build only warns
    assert "warning: no Node.js found; serving the web client as it is" in result.output
    assert len(served) == 4
    result = cli("run", "-d", url, "--build", ok=False)
    assert result.exit_code == 1
    assert len(served) == 4


def test_run_outside_a_checkout(cli, db_urls, monkeypatch: pytest.MonkeyPatch):
    import modora.http.serve

    monkeypatch.setattr(modora.http.serve, "serve", lambda config, server: None)
    url = db_urls("installed")
    cli("db", "init", "-d", url, "--admin-password", "admin")
    assert "web client" not in cli("run", "-d", url).output  # installed: nothing to build
    result = cli("run", "-d", url, "--build", ok=False)
    assert "--build: no frontend/ folder" in result.output
