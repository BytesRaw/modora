# SPDX-License-Identifier: Apache-2.0
"""The ``studio`` addon: changes to screens made in the client (ARCHITECTURE §6.6)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from modora.addons.studio import controllers, models

if TYPE_CHECKING:
    from modora.orm import Environment

__all__ = ["controllers", "models", "uninstall"]


def uninstall(env: Environment) -> None:
    """Every screen is again what the modules define."""
    customizations = env["studio.customization"].search([])
    generated = customizations.filtered("generated").mapped("view_id")
    customizations.mapped("extension_id").unlink()
    customizations.unlink()
    generated.unlink()
