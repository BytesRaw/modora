# SPDX-License-Identifier: Apache-2.0
"""Shared pytest configuration for the whole workspace.

The database fixtures and the ``--db=sqlite|pg`` switch live in the ``modora.tests.fixtures``
plugin, so addon distributions can use them too.
"""

import os

pytest_plugins = ["modora.tests.fixtures", "pytester"]


def pytest_terminal_summary(terminalreporter):
    """On GitHub, name the failed tests on the run's page: its logs need rights to read."""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    failed = [*terminalreporter.stats.get("failed", []), *terminalreporter.stats.get("error", [])]
    for report in failed[:8]:  # GitHub shows ten of a step
        text = f"{report.nodeid}\n{report.longreprtext[-1500:]}"
        text = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        terminalreporter.write_line(f"::error title=Failed test::{text}")
