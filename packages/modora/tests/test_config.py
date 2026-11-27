# SPDX-License-Identifier: Apache-2.0
from pathlib import Path

import pytest

from modora.config import OPTIONS, Config, ConfigError


@pytest.fixture
def conf_file(tmp_path: Path) -> Path:
    path = tmp_path / "modora.conf"
    path.write_text(
        "[modora]\ndb_url = sqlite:///from-file.db\nhttp_port = 9000\nworkers = 3\n"
        "addons_path = a, b\nwith_demo = yes\n",
        encoding="utf-8",
    )
    return path


def test_defaults(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)  # no ./modora.conf here
    config = Config.load(environ={})
    for option in OPTIONS:
        assert config[option.name] == option.default
        assert config.source(option.name) == "default"
    assert config.file is None


def test_file_overrides_defaults(conf_file: Path) -> None:
    config = Config.load(environ={}, file=conf_file)
    assert config.db_url == "sqlite:///from-file.db"
    assert config.http_port == 9000
    assert config.addons_path == ("a", "b")
    assert config.with_demo is True
    assert config.source("http_port") == "file"
    assert config.source("log_level") == "default"


def test_env_overrides_file(conf_file: Path) -> None:
    environ = {"MODORA_HTTP_PORT": "9100", "MODORA_WITH_DEMO": "off"}
    config = Config.load(environ=environ, file=conf_file)
    assert config.http_port == 9100
    assert config.with_demo is False
    assert config.source("http_port") == "env"
    assert config.workers == 3  # still from the file


def test_cli_overrides_env_and_file(conf_file: Path) -> None:
    environ = {"MODORA_HTTP_PORT": "9100", "MODORA_DB_URL": "sqlite:///env.db"}
    config = Config.load(
        {"http_port": 9200, "db_url": None, "addons_path": ["x"]}, environ=environ, file=conf_file
    )
    assert config.http_port == 9200
    assert config.source("http_port") == "cli"
    assert config.db_url == "sqlite:///env.db"  # None on the CLI means "not given"
    assert config.addons_path == ("x",)


def test_config_file_from_env(conf_file: Path) -> None:
    config = Config.load(environ={"MODORA_CONFIG": str(conf_file)})
    assert config.file == conf_file
    assert config.http_port == 9000


def test_default_file_in_cwd(conf_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(conf_file.parent)
    assert Config.load(environ={}).http_port == 9000


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"environ": {"MODORA_HTTP_PORT": "abc"}}, "MODORA_HTTP_PORT"),
        ({"environ": {"MODORA_LIST_DB": "maybe"}}, "not a boolean"),
        ({"environ": {}, "file": "missing.conf"}, "not found"),
    ],
)
def test_invalid_values(kwargs: dict, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        Config.load(**kwargs)


def test_unknown_options(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="unknown option"):
        Config.load({"nope": 1}, environ={})
    path = tmp_path / "bad.conf"
    path.write_text("[modora]\nnope = 1\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="nope"):
        Config.load(environ={}, file=path)


def test_cli_type_check() -> None:
    with pytest.raises(ConfigError, match="expects int"):
        Config.load({"http_port": True}, environ={})


def test_config_is_read_only() -> None:
    config = Config.load(environ={})
    with pytest.raises(TypeError):
        config["db_url"] = "x"  # type: ignore[index]
