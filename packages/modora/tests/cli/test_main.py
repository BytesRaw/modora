# SPDX-License-Identifier: Apache-2.0
from pathlib import Path

import click
import pytest
import typer
from typer.testing import CliRunner

import modora
from modora.cli import app

runner = CliRunner()

COMMANDS = [
    "shell",
    "run",
    "module",
    "db",
    "jobs",
    "test",
    "i18n",
    "scaffold",
    "config",
    "web",
    "introspect",
]


def test_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == f"modora {modora.__version__}"


def test_help_lists_commands() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for command in COMMANDS:
        assert command in result.output


def _commands(group: click.Group, prefix: tuple[str, ...] = ()) -> list[tuple[str, ...]]:
    found = [prefix]
    for name, command in group.commands.items():
        if isinstance(command, click.Group):
            found += _commands(command, (*prefix, name))
        else:
            found.append((*prefix, name))
    return found


def test_every_command_has_help() -> None:
    """Every command's --help renders (Rich reads brackets in help texts as markup)."""
    commands = _commands(typer.main.get_command(app))  # type: ignore[arg-type]
    assert ("test",) in commands
    for command in commands:
        result = runner.invoke(app, [*command, "--help"])
        assert result.exit_code == 0, (command, result.output, result.exception)
        assert "Usage" in result.output


def test_config_command_shows_sources(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MODORA_HTTP_PORT", "9100")
    (tmp_path / "modora.conf").write_text("[modora]\nworkers = 4\n", encoding="utf-8")
    result = runner.invoke(app, ["config", "-d", "sqlite:///cli.db"])
    assert result.exit_code == 0, result.output
    lines = {line.split("=")[0].strip(): line for line in result.output.splitlines()}
    assert "sqlite:///cli.db" in lines["db_url"]
    assert lines["db_url"].endswith("# cli")
    assert lines["http_port"].endswith("# env")
    assert lines["workers"].endswith("# file")
    assert lines["log_level"].endswith("# default")


def test_config_error_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MODORA_HTTP_PORT", "not-a-number")
    result = runner.invoke(app, ["config"])
    assert result.exit_code == 1
    assert "MODORA_HTTP_PORT" in result.output
