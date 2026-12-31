# SPDX-License-Identifier: Apache-2.0
"""HTTP controllers of ``mail``: incoming email posted by providers, private links."""

from modora.addons.mail.controllers import inbound, link

__all__ = ["inbound", "link"]
