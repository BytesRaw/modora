# SPDX-License-Identifier: Apache-2.0
"""Check that every installed distribution uses an OSI-approved license.

Run:  uv run python tools/check_licenses.py [--verbose]

The license of a distribution is read from its metadata, in this order:
``License-Expression`` (PEP 639), ``License :: OSI Approved :: …`` classifiers, then a short
``License`` field. A distribution passes when every license it names is in ``ALLOWED``.
``EXCEPTIONS`` lists distributions whose metadata is incomplete but whose license was checked
by hand; each entry records the license and why it is accepted.
"""

from __future__ import annotations

import argparse
import re
import sys
from importlib.metadata import Distribution, distributions

# OSI-approved licenses compatible with distributing Modora under Apache-2.0.
ALLOWED = {
    "0BSD",
    "Apache-2.0",
    "BSD-2-Clause",
    "BSD-3-Clause",
    "CC0-1.0",  # public-domain dedication (used by some data/typing packages)
    "ISC",
    "LGPL-2.1-only",
    "LGPL-2.1-or-later",
    "LGPL-3.0-only",
    "LGPL-3.0-or-later",
    "MIT",
    "MIT-0",
    "MPL-2.0",
    "PSF-2.0",
    "Python-2.0",
    "Unlicense",
    "Zlib",
}

# Normalise free-form license names and classifier names to SPDX identifiers.
ALIASES = {
    "apache 2.0": "Apache-2.0",
    "apache license 2.0": "Apache-2.0",
    "apache software license": "Apache-2.0",
    "apache-2.0": "Apache-2.0",
    "apache license, version 2.0": "Apache-2.0",
    "bsd": "BSD-3-Clause",
    "bsd license": "BSD-3-Clause",
    "bsd-2-clause": "BSD-2-Clause",
    "bsd-3-clause": "BSD-3-Clause",
    "3-clause bsd license": "BSD-3-Clause",
    "new bsd license": "BSD-3-Clause",
    "isc": "ISC",
    "isc license": "ISC",
    "isc license (iscl)": "ISC",
    "mit": "MIT",
    "mit license": "MIT",
    "mozilla public license 2.0 (mpl 2.0)": "MPL-2.0",
    "mpl-2.0": "MPL-2.0",
    "python software foundation license": "PSF-2.0",
    "psf": "PSF-2.0",
    "psf-2.0": "PSF-2.0",
    "gnu lesser general public license v3 (lgplv3)": "LGPL-3.0-only",
    "gnu lesser general public license v3 or later (lgplv3+)": "LGPL-3.0-or-later",
    "gnu lesser general public license v2 or later (lgplv2+)": "LGPL-2.1-or-later",
    "lgpl-3.0-only": "LGPL-3.0-only",
    "lgplv3": "LGPL-3.0-only",
    "the unlicense (unlicense)": "Unlicense",
    "zlib/libpng license": "Zlib",
}

# Distributions of this workspace are Apache-2.0 by definition.
OWN_PREFIXES = ("modora",)

# name -> (license, reason). Keep this list short and justified.
EXCEPTIONS: dict[str, tuple[str, str]] = {
    # Docs build only (the `docs` group), never shipped. Its classifiers name the GPL because the
    # source tree's tools/editors/emacs/rst.el is GPL-3.0; that file is not in the wheel, whose
    # files are public domain (0BSD) or BSD-2-Clause (COPYING.rst).
    "docutils": ("0BSD AND BSD-2-Clause", "the only GPL file, an Emacs mode, is not installed"),
}


def _normalise(name: str) -> str:
    return ALIASES.get(name.strip().lower(), name.strip())


def licenses_of(dist: Distribution) -> list[str]:
    """SPDX identifiers the distribution declares (empty if it declares nothing usable)."""
    meta = dist.metadata
    expression = meta.get("License-Expression")
    if expression:
        # "MIT OR Apache-2.0", "(BSD-3-Clause AND MIT)": keep identifiers, drop operators.
        tokens = re.split(r"[\s()]+", expression)
        return [_normalise(t) for t in tokens if t and t.upper() not in {"AND", "OR", "WITH"}]
    found = [
        _normalise(classifier.rsplit("::", 1)[-1])
        for classifier in meta.get_all("Classifier") or []
        if classifier.startswith("License :: OSI Approved ::")
    ]
    if found:
        return found
    raw = (meta.get("License") or "").strip()
    if raw and len(raw) < 80 and "\n" not in raw:
        return [_normalise(raw)]
    return []


def is_allowed(dist: Distribution, found: list[str]) -> bool:
    expression = dist.metadata.get("License-Expression") or ""
    if " OR " in expression.upper():  # dual licensed: one acceptable choice is enough
        return any(name in ALLOWED for name in found)
    return bool(found) and all(name in ALLOWED for name in found)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--verbose", "-v", action="store_true", help="list every distribution")
    args = parser.parse_args()

    problems: list[str] = []
    seen: set[str] = set()
    for dist in sorted(distributions(), key=lambda d: (d.metadata["Name"] or "").lower()):
        name = dist.metadata["Name"] or "?"
        key = name.lower().replace("_", "-")
        if key in seen:
            continue
        seen.add(key)
        if key.startswith(OWN_PREFIXES):
            continue
        if key in EXCEPTIONS:
            license_, reason = EXCEPTIONS[key]
            if args.verbose:
                print(f"  {name:<32} {license_}  (exception: {reason})")
            continue
        found = licenses_of(dist)
        ok = is_allowed(dist, found)
        if args.verbose or not ok:
            print(f"{'  ' if ok else '! '}{name:<32} {', '.join(found) or 'UNKNOWN'}")
        if not ok:
            problems.append(name)

    if problems:
        print(f"\n{len(problems)} distribution(s) without an allowed OSI license: {problems}")
        print("Fix the dependency, or add a justified entry to EXCEPTIONS in this script.")
        return 1
    print(f"license check passed ({len(seen)} distributions)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
