# SPDX-License-Identifier: Apache-2.0
"""``modora test``: run the tests of installed addons against a database (PLAN P7.8).

An addon's tests are the ``unittest`` test classes in its ``tests`` package
(``modora/addons/<name>/tests/test_*.py``). ``--tags`` selects them with comma-separated
specs ``[-][tag][/module][:Class[.method]]``:

* ``/shop``: the tests of ``shop``; ``slow``: classes tagged ``slow``;
* ``/shop:TestOrder.test_total``: one test (even one tagged ``-standard``); ``-slow``: not the
  slow ones.

Without a positive spec, the ``standard`` tests (every class not tagged ``-standard``) of the
installed modules run.
"""

from __future__ import annotations

import importlib
import pkgutil
import sys
import unittest
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import IO, TYPE_CHECKING, Any

from modora.tests.case import DEFAULT_TAGS, addon_of, registry_provider

if TYPE_CHECKING:
    from modora.orm import Registry

__all__ = ["TagSpec", "parse_tags", "run_tests", "selected_tests"]


@dataclass(frozen=True, slots=True)
class TagSpec:
    """One ``--tags`` item."""

    negative: bool
    tag: str | None
    module: str | None
    cls: str | None
    method: str | None

    def matches(self, test: unittest.TestCase) -> bool:
        cls = type(test)
        if self.tag and self.tag not in getattr(cls, "test_tags", DEFAULT_TAGS):
            return False
        if self.module and addon_of(cls) != self.module:
            return False
        if self.cls and cls.__name__ != self.cls:
            return False
        return not (self.method and test._testMethodName != self.method)


def parse_tags(spec: str | None) -> list[TagSpec]:
    """``"/shop,-slow"`` → specs."""
    result = []
    for item in (spec or "").split(","):
        item = item.strip()
        if not item:
            continue
        negative = item.startswith("-")
        item = item.lstrip("+-")
        item, _, target = item.partition(":")
        tag, _, module = item.partition("/")
        cls, _, method = target.partition(".")
        if not tag and not negative and not cls:
            tag = "standard"  # /shop: the standard tests of shop
        result.append(TagSpec(negative, tag or None, module or None, cls or None, method or None))
    return result


def _walk(suite: unittest.TestSuite) -> Iterator[unittest.TestCase]:
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _walk(item)
        else:
            yield item  # type: ignore[misc]


def addon_tests(module: str) -> list[unittest.TestCase]:
    """The tests of addon ``module`` (none when it has no ``tests`` package)."""
    package_name = f"modora.addons.{module}.tests"
    try:
        package = importlib.import_module(package_name)
    except ModuleNotFoundError as exc:
        if exc.name in (package_name, f"modora.addons.{module}"):
            return []
        raise
    loader = unittest.TestLoader()
    tests: list[unittest.TestCase] = []
    for info in pkgutil.iter_modules(package.__path__):
        if not info.name.startswith("test"):
            continue
        loaded = importlib.import_module(f"{package_name}.{info.name}")
        tests.extend(_walk(loader.loadTestsFromModule(loaded)))
    return tests


def selected_tests(modules: Iterable[str], tags: str | None) -> list[unittest.TestCase]:
    """The tests of ``modules`` that ``tags`` selects."""
    specs = parse_tags(tags)
    positive = [spec for spec in specs if not spec.negative] or [
        TagSpec(False, "standard", None, None, None)
    ]
    negative = [spec for spec in specs if spec.negative]
    wanted = {spec.module for spec in positive if spec.module}
    chosen = []
    for module in modules:
        if wanted and module not in wanted:
            continue
        for test in addon_tests(module):
            if any(spec.matches(test) for spec in positive) and not any(
                spec.matches(test) for spec in negative
            ):
                chosen.append(test)
    return chosen


def run_tests(
    registry: Registry, tags: str | None = None, *, stream: IO[str] | None = None,
    verbosity: int = 2,
) -> unittest.TestResult:  # fmt: skip
    """Run the selected tests of the registry's modules on its database."""
    tests = selected_tests(registry.modules, tags)

    def provide(_module: str | None) -> Any:
        return registry

    token = registry_provider.set(provide)
    try:
        runner = unittest.TextTestRunner(stream=stream or sys.stderr, verbosity=verbosity)
        return runner.run(unittest.TestSuite(tests))
    finally:
        registry_provider.reset(token)
