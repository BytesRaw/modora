# SPDX-License-Identifier: Apache-2.0
"""Test cases for addon tests (ARCHITECTURE §11, PLAN P7.8).

::

    from modora.tests import TransactionCase, tagged

    @tagged("slow")
    class TestOrder(TransactionCase):
        @classmethod
        def setUpClass(cls):
            super().setUpClass()
            cls.customer = cls.env["contact.contact"].create({"name": "Test customer"})

        def test_total(self):
            ...

The class runs in one transaction on a database with its addon installed, rolled back at the
end; each test runs in a savepoint rolled back after it, so tests see the class's records
but not each other's changes. ``self.env`` is a superuser environment.

Where the database comes from depends on who runs the tests: ``modora test -d …`` uses the
given database; under pytest (the ``modora.tests.fixtures`` plugin) each addon gets a fresh
database with the addon and its demo data installed, on SQLite or PostgreSQL (``--db``).
"""

from __future__ import annotations

import unittest
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any, ClassVar

from modora.tests import assert_query_count, run_jobs

if TYPE_CHECKING:
    from modora.db import Cursor
    from modora.orm import Environment, Registry

__all__ = ["DEFAULT_TAGS", "TransactionCase", "addon_of", "registry_provider", "tagged"]

DEFAULT_TAGS = frozenset({"standard"})

registry_provider: ContextVar[Callable[[str | None], Registry] | None] = ContextVar(
    "modora_test_registry_provider", default=None
)
"""Gives the registry tests of an addon run on (set by ``modora test`` and the pytest
plugin)."""


def addon_of(cls: type) -> str | None:
    """The addon a test class belongs to (from its module, ``modora.addons.<name>.…``)."""
    explicit = getattr(cls, "test_module", None)
    if explicit:
        return explicit
    for parts in (cls.__module__.split("."), _file_parts(cls)):
        for i in range(len(parts) - 2):  # the module may be named after other folders
            if parts[i] == "modora" and parts[i + 1] == "addons":
                return parts[i + 2]
    return None


def _file_parts(cls: type) -> list[str]:
    import sys
    from pathlib import Path

    module = sys.modules.get(cls.__module__)
    file = getattr(module, "__file__", None)
    return list(Path(file).parts) if file else []


def tagged(*tags: str) -> Callable[[type], type]:
    """Tag a test class: ``@tagged("slow", "-standard")`` (``-tag`` removes a tag)."""

    def decorate(cls: type) -> type:
        current = set(getattr(cls, "test_tags", DEFAULT_TAGS))
        for tag in tags:
            if tag.startswith("-"):
                current.discard(tag[1:])
            else:
                current.add(tag)
        cls.test_tags = frozenset(current)  # type: ignore[attr-defined]
        return cls

    return decorate


class TransactionCase(unittest.TestCase):
    """A test class in one rolled-back transaction, each test in a savepoint."""

    test_tags: ClassVar[frozenset[str]] = DEFAULT_TAGS
    test_module: ClassVar[str | None] = None
    """The addon whose database the class needs, when its module is not in an addon."""

    registry: ClassVar[Registry]
    cr: ClassVar[Cursor]
    env: ClassVar[Environment]

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        from modora.orm import SUPERUSER_ID, Environment

        provider = registry_provider.get()
        if provider is None:
            raise unittest.SkipTest("no Modora database (run with `modora test` or pytest)")
        cls.registry = provider(addon_of(cls))
        cls.cr = cls.registry.cursor()
        cls.addClassCleanup(cls.cr.close)
        cls.env = Environment(cls.cr, SUPERUSER_ID, {"lang": "en_US", "tz": "UTC"}, su=True)

    def setUp(self) -> None:
        super().setUp()
        self.env.flush_all()
        savepoint = self.cr.connection.begin_nested()

        def rollback() -> None:
            if savepoint.is_active:
                savepoint.rollback()
            self.env.invalidate_all(flush=False)

        self.addCleanup(rollback)

    @contextmanager
    def assertQueryCount(self, expected: int, *, exact: bool = True) -> Iterator[None]:
        """The block runs ``expected`` SQL statements (a performance contract)."""
        with assert_query_count(self.env, expected, exact=exact):
            yield

    def run_jobs(self, **kwargs: Any) -> int:
        """Run the jobs the test queued (:func:`modora.tests.run_jobs`)."""
        return run_jobs(self.env, **kwargs)

    def ref(self, xml_id: str) -> Any:
        """The record with external id ``xml_id``."""
        return self.env.ref(xml_id)
