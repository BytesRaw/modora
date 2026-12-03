# SPDX-License-Identifier: Apache-2.0
"""Sphinx configuration of the Modora documentation site.

Build:  uv run --group docs sphinx-build -W --keep-going docs docs/_build/html
Pages are Markdown (MyST); the Python API reference is generated from docstrings (autodoc).
"""

from __future__ import annotations

import modora

project = "Modora"
author = "Fasil, Bytesraw"
copyright = "2026, Bytesraw"
release = modora.__version__
version = ".".join(release.split(".")[:2])

extensions = [
    "myst_parser",
    "sphinx.ext.autodoc",
    "sphinx.ext.napoleon",
    "sphinx.ext.viewcode",
    "sphinx_copybutton",
]

source_suffix = {".md": "markdown"}
root_doc = "index"
exclude_patterns = ["_build", "README.md"]

# Markdown: GitHub-style heading anchors (#reference-flows-plan-p92), fenced directives,
# definition lists and "colon fences" for notes.
myst_enable_extensions = ["colon_fence", "deflist", "fieldlist", "smartquotes"]
myst_heading_anchors = 3

# API reference
autodoc_member_order = "bysource"
autodoc_typehints = "signature"
autodoc_preserve_defaults = True
autodoc_default_options = {"members": True, "show-inheritance": False}
napoleon_google_docstring = False
napoleon_numpy_docstring = False
add_module_names = False
# Type hints name `Node` in both modora.ui and modora.report; autodoc cannot tell which one a
# bare annotation means, and the link is not worth a warning.
suppress_warnings = ["ref.python"]

# Mermaid diagrams are shown as their source (no JavaScript renderer is loaded).
highlight_language = "python"
pygments_style = "friendly"
pygments_dark_style = "monokai"

html_theme = "furo"
html_title = f"Modora {release}"
html_static_path = ["_static"]
html_css_files = ["modora.css"]
html_theme_options = {
    "source_repository": "https://github.com/BytesRaw/modora/",
    "source_branch": "main",
    "source_directory": "docs/",
    "light_css_variables": {"color-brand-primary": "#2f5bd3", "color-brand-content": "#2f5bd3"},
    "dark_css_variables": {"color-brand-primary": "#8aa8ff", "color-brand-content": "#8aa8ff"},
}
html_show_sourcelink = False
copybutton_prompt_text = r"\$ |>>> |\.\.\. "
copybutton_prompt_is_regexp = True


def _model_signature(app, what, name, obj, options, signature, return_annotation):
    """Models are never instantiated: show ``class Model``, not ``class Model(*args, **kwargs)``."""
    from modora.orm.models import BaseModel

    if what == "class" and isinstance(obj, type) and issubclass(obj, BaseModel):
        return "", None
    return None


def setup(app):
    app.connect("autodoc-process-signature", _model_signature)
