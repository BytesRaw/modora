# SPDX-License-Identifier: Apache-2.0
"""Shared pytest configuration for the whole workspace.

The database fixtures and the ``--db=sqlite|pg`` switch live in the ``modora.tests.fixtures``
plugin, so addon distributions can use them too.
"""

pytest_plugins = ["modora.tests.fixtures", "pytester"]
