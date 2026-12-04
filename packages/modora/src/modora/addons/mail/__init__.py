# SPDX-License-Identifier: Apache-2.0
"""The ``mail`` addon: discussion threads on records (messages, followers, activities), email
templates rendered with minijinja, outgoing email sent through jobs and incoming email (ARCHITECTURE §9.3)."""

from modora.addons.mail import controllers, models

__all__ = ["controllers", "models"]
