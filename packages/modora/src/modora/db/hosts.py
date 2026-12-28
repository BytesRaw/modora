# SPDX-License-Identifier: Apache-2.0
"""Which database serves which host name (``modora host …``, ARCHITECTURE §3.1).

The table ``modora_host`` is in the configured database (``db_url``), so every web server of an
installation sees the same one. It belongs to who runs the server: no model describes it, so
neither the administrators of that database nor those of the others reach it.

Without a row, ``dbfilter`` alone decides. With one, a listed host uses its database and nothing
else, and a host that is not listed is unknown (unless ``dbfilter`` finds it by its name).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

import sqlalchemy as sa
from sqlalchemy import exc as sa_exc
from sqlalchemy.engine import make_url

from modora.db.manage import (
    database_exists,
    database_name,
    list_databases,
    listed_names,
    resolve_url,
    server_engine,
)

if TYPE_CHECKING:
    from modora.config import Config

__all__ = ["Host", "HostTable", "databases_with_jobs", "normalize_host", "read_served"]

_TABLE = sa.Table(
    "modora_host",
    sa.MetaData(),
    sa.Column("host", sa.String(253), primary_key=True),
    sa.Column("database", sa.String(63), nullable=False),
    sa.Column("is_main", sa.Boolean, nullable=False),
)
_LABEL = r"[a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?"
_HOST = re.compile(rf"^{_LABEL}(\.{_LABEL})*$")


@dataclass(frozen=True)
class Host:
    name: str
    database: str
    is_main: bool
    """The one whose address is in links (the database's ``web.base_url``)."""


def normalize_host(value: str) -> str:
    """A host name as browsers send it: lower case, ASCII, without a dot at the end."""
    host = value.strip().lower().rstrip(".")
    if not host.isascii():
        try:
            host = host.encode("idna").decode("ascii")
        except UnicodeError:
            raise ValueError(f"invalid host name {value!r}") from None
    if len(host) > 253 or not _HOST.match(host):
        raise ValueError(f"invalid host name {value!r}: give the name alone, like shop.example.com")
    return host


def _read(conn: sa.Connection) -> list[Host]:
    if not sa.inspect(conn).has_table(_TABLE.name):
        return []
    rows = conn.execute(sa.select(_TABLE).order_by(_TABLE.c.database, _TABLE.c.host))
    return [Host(row.host, row.database, bool(row.is_main)) for row in rows]


def read_served(configured: str) -> tuple[list[str], Mapping[str, str]]:
    """The databases next to the configured one (:func:`~modora.db.manage.list_databases`) and
    the database of each listed host, over one connection."""
    if make_url(configured).get_backend_name() == "sqlite":
        return list_databases(configured), {h.name: h.database for h in HostTable(configured).all()}
    engine = server_engine(configured)
    try:
        with engine.connect() as conn:
            return listed_names(conn), {h.name: h.database for h in _read(conn)}
    except sa_exc.OperationalError:
        if database_exists(configured):
            raise
        return list_databases(configured), {}  # it is not created yet
    finally:
        engine.dispose()


def databases_with_jobs(config: Config) -> list[str]:
    """The URLs of the databases whose jobs and scheduled actions this installation runs: the
    configured one, those with a host name, and those a ``dbfilter`` that somebody chose matches.

    Serving a page to who asks for it is one thing, sending the emails of a database another: with
    the default filter, which matches every database of the server, a copy of last month's data
    beside the real one stays quiet."""
    names, hosts = read_served(config.db_url)
    chosen = {name for name in hosts.values() if name in names}
    pattern = str(config.dbfilter)
    if config.source("dbfilter") != "default":
        regex = re.compile(pattern.replace("%h", ".+").replace("%d", "[^.]+"))
        chosen.update(name for name in names if regex.fullmatch(name))
    chosen.discard(database_name(config.db_url) or "")
    return [config.db_url, *(resolve_url(config.db_url, name) for name in sorted(chosen))]


class HostTable:
    """The host names in the database at ``configured``."""

    def __init__(self, configured: str) -> None:
        self.url = configured

    def all(self) -> list[Host]:
        if not database_exists(self.url):
            return []
        engine = server_engine(self.url)
        try:
            with engine.connect() as conn:
                return _read(conn)
        finally:
            engine.dispose()

    def add(self, host: str, database: str, *, main: bool = False) -> tuple[Host, Host | None]:
        """Give ``host`` to ``database``. The first host of a database is its main one; with
        ``main`` this one becomes it. Returns the host and the main one there was before."""
        name = normalize_host(host)
        if not database_exists(self.url):
            raise FileNotFoundError(
                f"the configured database {make_url(self.url).database} does not exist: host names "
                "are kept in it (run `modora db init`)"
            )
        engine = server_engine(self.url)
        try:
            with engine.begin() as conn:
                _TABLE.create(conn, checkfirst=True)
                hosts = _read(conn)
                taken = next((h for h in hosts if h.name == name), None)
                if taken is not None and taken.database != database:
                    raise ValueError(
                        f"{name} belongs to database {taken.database}: remove it first"
                    )
                before = next((h for h in hosts if h.database == database and h.is_main), None)
                main = main or before is None or before.name == name
                if main:
                    conn.execute(
                        sa.update(_TABLE).where(_TABLE.c.database == database).values(is_main=False)
                    )
                if taken is None:
                    conn.execute(
                        sa.insert(_TABLE).values(host=name, database=database, is_main=main)
                    )
                else:
                    conn.execute(
                        sa.update(_TABLE).where(_TABLE.c.host == name).values(is_main=main)
                    )
            return Host(name, database, main), before
        finally:
            engine.dispose()

    def remove(self, host: str) -> tuple[Host, Host | None]:
        """Forget ``host``. When it was the main one, the next of its database takes its place.
        Returns the host and the database's main one from now on."""
        name = normalize_host(host)
        hosts = {h.name: h for h in self.all()}
        if name not in hosts:
            raise ValueError(f"{name} is not listed")
        gone = hosts.pop(name)
        rest = [h for h in hosts.values() if h.database == gone.database]
        main = next((h for h in rest if h.is_main), rest[0] if rest else None)
        engine = server_engine(self.url)
        try:
            with engine.begin() as conn:
                conn.execute(sa.delete(_TABLE).where(_TABLE.c.host == name))
                if main is not None and not main.is_main:
                    conn.execute(
                        sa.update(_TABLE).where(_TABLE.c.host == main.name).values(is_main=True)
                    )
                    main = Host(main.name, main.database, True)
        finally:
            engine.dispose()
        return gone, main

    def forget_database(self, database: str) -> list[str]:
        """Remove the hosts of a dropped database; returns them."""
        names = [h.name for h in self.all() if h.database == database]
        if names:
            engine = server_engine(self.url)
            try:
                with engine.begin() as conn:
                    conn.execute(sa.delete(_TABLE).where(_TABLE.c.host.in_(names)))
            finally:
                engine.dispose()
        return names
