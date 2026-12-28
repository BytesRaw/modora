# SPDX-License-Identifier: Apache-2.0
"""Configuration loading.

Every setting is an :class:`Option`. Values are resolved with this precedence, highest first:

1. command-line options (passed in as a mapping by the CLI),
2. ``MODORA_<NAME>`` environment variables,
3. the ``[modora]`` section of an INI file (``modora.conf``),
4. the option's default.

A :class:`Config` is immutable once loaded, so it can be shared between threads.
"""

from __future__ import annotations

import configparser
import os
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from modora.tools.filestore import Storage

__all__ = ["OPTIONS", "Config", "ConfigError", "Option", "Source"]

Source = Literal["cli", "env", "file", "default"]
ENV_PREFIX = "MODORA_"
SECTION = "modora"
DEFAULT_CONFIG_FILE = "modora.conf"


class ConfigError(ValueError):
    """A configuration value could not be parsed or is unknown."""


def _parse_bool(raw: str) -> bool:
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off", ""}:
        return False
    raise ValueError(f"not a boolean: {raw!r}")


def _parse_list(raw: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in raw.split(",") if item.strip())


_PARSERS: dict[type, Callable[[str], Any]] = {
    str: str,
    int: int,
    bool: _parse_bool,
    tuple: _parse_list,
}


@dataclass(frozen=True, slots=True)
class Option:
    """One configuration setting."""

    name: str
    type: type
    default: Any
    help: str
    secret: bool = False
    """Not shown by ``modora config``."""

    @property
    def env_var(self) -> str:
        return ENV_PREFIX + self.name.upper()

    def parse(self, raw: Any, origin: str) -> Any:
        """Convert ``raw`` (a string from env/file, or a typed CLI value) to the option type."""
        if not isinstance(raw, str):
            if self.type is tuple and isinstance(raw, list | tuple):
                return tuple(str(item) for item in raw)
            if isinstance(raw, self.type) and not (self.type is int and isinstance(raw, bool)):
                return raw
            raise ConfigError(f"{origin}: {self.name} expects {self.type.__name__}, got {raw!r}")
        try:
            return _PARSERS[self.type](raw)
        except ValueError as exc:
            raise ConfigError(f"{origin}: invalid value for {self.name}: {exc}") from None


OPTIONS: tuple[Option, ...] = (
    Option("db_url", str, "sqlite:///modora.db", "database URL (sqlite:///… or postgresql://…)"),
    Option("db_pool_size", int, 10, "connections each process keeps open to a database"),
    Option("db_pool_overflow", int, 5, "connections a process adds to them under load"),
    Option(
        "db_pool_timeout",
        int,
        3,
        "seconds a request waits for a connection when all are in use (then: 503)",
    ),
    Option(
        "db_idle",
        int,
        15,
        "minutes after which a process that serves several databases unloads one nobody uses "
        "(0: never)",
    ),
    Option("addons_path", tuple, (), "extra folders containing addons, comma-separated"),
    Option("data_dir", str, ".modora", "directory for the file store and other runtime data"),
    Option(
        "file_store",
        str,
        "",
        "where files are kept: s3://<bucket>[/<prefix>], or empty for data_dir",
    ),
    Option(
        "backup_to",
        str,
        "",
        "where backups go: a folder, s3://<bucket>[/<prefix>], or empty for data_dir/backups",
    ),
    Option(
        "file_downloads",
        str,
        "server",
        "server: Modora sends files of a bucket; signed: browsers fetch them from it",
    ),
    Option("s3_endpoint", str, "", "address of the S3-compatible service (empty: Amazon S3)"),
    Option("s3_public_endpoint", str, "", "its address for browsers, if it is another"),
    Option("s3_region", str, "us-east-1", "region of the bucket"),
    Option("s3_access_key", str, "", "access key of the bucket"),
    Option("s3_secret_key", str, "", "secret key of the bucket", secret=True),
    Option("http_host", str, "127.0.0.1", "HTTP interface to bind"),
    Option("http_port", int, 8069, "HTTP port"),
    Option("workers", int, 0, "HTTP worker processes (0: single process)"),
    Option(
        "stop_delay",
        int,
        0,
        "seconds to serve on after a stop signal while /web/ready says 503 to the proxy",
    ),
    Option("job_workers", int, 0, "job worker processes started by `modora run`"),
    Option("dbfilter", str, ".*", "regular expression of database names served"),
    Option("list_db", bool, True, "allow listing databases over HTTP"),
    Option("proxy_mode", bool, False, "trust X-Forwarded-* headers"),
    Option("max_request_size", int, 128 * 1024 * 1024, "largest request body accepted, in bytes"),
    Option("with_demo", bool, False, "load demo data when installing modules"),
    Option(
        "allow_scripts",
        bool,
        False,
        "run the Python scripts written in the client (they can do what the server can)",
    ),
    Option("log_level", str, "info", "debug, info, warning, error or critical"),
    Option("log_slow_ms", int, 2000, "log HTTP requests slower than this, in ms (0: never)"),
    Option(
        "metrics_token",
        str,
        "",
        "serve /web/metrics to who sends this token (empty: not served)",
        secret=True,
    ),
    Option("dev", tuple, (), "developer features, comma-separated: reload, debug"),
)
_BY_NAME: dict[str, Option] = {option.name: option for option in OPTIONS}


class Config(Mapping[str, Any]):
    """Resolved, read-only configuration. Values are reachable as keys or attributes."""

    __slots__ = ("_sources", "_values", "file")

    def __init__(
        self, values: Mapping[str, Any], sources: Mapping[str, Source], file: Path | None
    ) -> None:
        self._values = dict(values)
        self._sources = dict(sources)
        self.file = file

    @classmethod
    def load(
        cls,
        cli: Mapping[str, Any] | None = None,
        *,
        environ: Mapping[str, str] | None = None,
        file: str | os.PathLike[str] | None = None,
    ) -> Config:
        """Resolve all options.

        ``cli`` holds values given on the command line; ``None`` values mean "not given".
        ``environ`` defaults to :data:`os.environ`. ``file`` is the INI file to read; when it is
        omitted, ``MODORA_CONFIG`` or ``./modora.conf`` (if it exists) is used.
        """
        cli = {key: value for key, value in (cli or {}).items() if value is not None}
        environ = os.environ if environ is None else environ
        for key in cli:
            if key not in _BY_NAME:
                raise ConfigError(f"command line: unknown option {key!r}")

        path = cls._config_path(file, environ)
        from_file = cls._read_file(path) if path else {}

        values: dict[str, Any] = {}
        sources: dict[str, Source] = {}
        for option in OPTIONS:
            if option.name in cli:
                values[option.name] = option.parse(cli[option.name], "command line")
                sources[option.name] = "cli"
            elif option.env_var in environ:
                values[option.name] = option.parse(environ[option.env_var], option.env_var)
                sources[option.name] = "env"
            elif option.name in from_file:
                values[option.name] = option.parse(from_file[option.name], str(path))
                sources[option.name] = "file"
            else:
                values[option.name] = option.default
                sources[option.name] = "default"
        return cls(values, sources, path)

    @staticmethod
    def _config_path(
        file: str | os.PathLike[str] | None, environ: Mapping[str, str]
    ) -> Path | None:
        if file is not None:
            path = Path(file)
            if not path.is_file():
                raise ConfigError(f"config file not found: {path}")
            return path
        if environ.get("MODORA_CONFIG"):
            path = Path(environ["MODORA_CONFIG"])
            if not path.is_file():
                raise ConfigError(f"MODORA_CONFIG: config file not found: {path}")
            return path
        default = Path(DEFAULT_CONFIG_FILE)
        return default if default.is_file() else None

    @staticmethod
    def _read_file(path: Path) -> dict[str, str]:
        parser = configparser.ConfigParser(interpolation=None)
        try:
            parser.read(path, encoding="utf-8")
        except configparser.Error as exc:
            raise ConfigError(f"{path}: {exc}") from None
        if not parser.has_section(SECTION):
            return {}
        values = dict(parser.items(SECTION))
        unknown = sorted(set(values) - set(_BY_NAME))
        if unknown:
            raise ConfigError(f"{path}: unknown option(s) {', '.join(unknown)}")
        return values

    def pool(self) -> dict[str, Any]:
        """The connection pool settings, as :class:`modora.db.Database` takes them."""
        return {
            "pool_size": max(1, int(self.db_pool_size)),
            "max_overflow": max(0, int(self.db_pool_overflow)),
            "pool_timeout": max(0, int(self.db_pool_timeout)),
        }

    def storage(self) -> Storage:
        """Where the files of the databases are (:mod:`modora.tools.filestore`)."""
        if self.file_downloads not in ("server", "signed"):
            raise ConfigError(f"file_downloads: {self.file_downloads!r} is not server or signed")
        try:
            return Storage(
                self.data_dir, str(self.file_store), signed=self.file_downloads == "signed",
                backup_to=str(self.backup_to),
                endpoint=self.s3_endpoint, public_endpoint=self.s3_public_endpoint,
                region=self.s3_region, access_key=self.s3_access_key,
                secret_key=self.s3_secret_key,
            )  # fmt: skip
        except ValueError as exc:
            raise ConfigError(str(exc)) from None

    def source(self, name: str) -> Source:
        """Where the value of ``name`` came from."""
        return self._sources[name]

    def __getitem__(self, name: str) -> Any:
        return self._values[name]

    def __getattr__(self, name: str) -> Any:
        try:
            return self._values[name]
        except KeyError:
            raise AttributeError(name) from None

    def __iter__(self) -> Iterator[str]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def __repr__(self) -> str:
        return f"Config({self._values!r})"
