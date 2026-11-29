# SPDX-License-Identifier: Apache-2.0
"""The ``mail`` addon: discussion threads on records (messages, followers, activities), email
templates rendered with minijinja and outgoing email sent through jobs (ARCHITECTURE §9.3)."""

from modora.addons.mail import models, views

__all__ = ["models", "views"]
