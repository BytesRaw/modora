# SPDX-License-Identifier: Apache-2.0
"""Views defined in Python (ARCHITECTURE §6): the ``@view`` decorator, the view definitions
of a registry and the validation of their architectures. The builders are in
:mod:`modora.ui`.
"""

from modora.views.definitions import VIEW_MODES, ViewDefinition, collect_views, view, view_records
from modora.views.validation import ViewError, validate

__all__ = [
    "VIEW_MODES",
    "ViewDefinition",
    "ViewError",
    "collect_views",
    "validate",
    "view",
    "view_records",
]
