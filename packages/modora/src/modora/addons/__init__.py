# SPDX-License-Identifier: Apache-2.0
"""Namespace of Modora addons: ``modora.addons.<name>``.

Addons ship in their own distributions and contribute ``modora/addons/<name>/``; extra
folders from ``--addons-path`` and the folders holding addons of editable installs are added
to ``__path__`` by the module loader (PLAN P3.1).
"""

from pkgutil import extend_path

__path__ = extend_path(__path__, __name__)
