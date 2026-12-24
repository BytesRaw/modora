# SPDX-License-Identifier: Apache-2.0
"""What leaves with the addon."""

from __future__ import annotations

from typing import Any


def uninstall(env: Any) -> None:
    """The window actions made for the pipelines (their menus go with the app's)."""
    pipelines = env["crm.pipeline"].sudo().with_context(active_test=False).search([])
    pipelines.mapped("menu_id").unlink()
    pipelines.mapped("action_id").unlink()
