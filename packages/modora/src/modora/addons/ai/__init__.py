# SPDX-License-Identifier: Apache-2.0
"""The ``ai`` addon: Ora, an assistant on every screen that acts with the signed-in user's
rights only (ARCHITECTURE §9.8). Model providers and their catalogue, conversations, runs with
their usage and cost, and budgets per user and company. The wire protocols live in
:mod:`modora.ai`."""

from modora.addons.ai import controllers, models

__all__ = ["controllers", "models"]
