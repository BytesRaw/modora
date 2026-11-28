# SPDX-License-Identifier: Apache-2.0
"""A database with ``base`` (and its demo data) installed once per test module."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from modora.orm import Environment, Registry


@pytest.fixture(scope="module")
def base_registry(install_modules) -> Iterator[Registry]:
    with install_modules(with_demo=True) as registry:
        yield registry


@pytest.fixture
def env(base_registry: Registry) -> Iterator[Environment]:
    """Superuser environment in a transaction rolled back after the test."""
    cr = base_registry.cursor()
    try:
        yield Environment(cr, 1, {}, su=True)
    finally:
        cr.close()
