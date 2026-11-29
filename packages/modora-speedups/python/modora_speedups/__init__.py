# SPDX-License-Identifier: Apache-2.0
"""Native speedups for Modora (ARCHITECTURE §12). Modora uses them through
:mod:`modora.tools.speedups`, which falls back to pure Python when this package is missing."""

from modora_speedups._native import __version__, encode_rows

__all__ = ["__version__", "encode_rows"]
