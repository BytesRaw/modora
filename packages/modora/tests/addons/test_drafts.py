# SPDX-License-Identifier: Apache-2.0
"""A form can be opened and edited with any field of any model on it (*Customize screens* puts
them there): each is computed for a record that does not exist yet and for the draft of one."""

from __future__ import annotations

from pathlib import Path

import modora
from modora.orm import Environment

BUILT_IN = sorted(
    p.name for p in (Path(modora.__file__).parent / "addons").iterdir()
    if (p / "__manifest__.py").exists()
)  # fmt: skip


def test_every_field_is_computed_for_drafts(install_modules):
    failed = []
    with install_modules(*BUILT_IN) as registry, registry.cursor() as cr:
        env = Environment(cr, 1, {"lang": "en_US"}, su=True)
        for name, cls in sorted(registry.models.items()):
            if cls._abstract:
                continue
            model = env[name]
            existing = model.with_context(active_test=False).search([], limit=1)
            for record in (model, existing) if existing else (model,):
                for field in model._fields:
                    try:
                        record.onchange({}, ["create_date"] if record else [], [field])
                    except Exception as exc:
                        what = "edited" if record else "new"
                        failed.append(f"{what} {name}.{field}: {type(exc).__name__}: {exc}")
        cr.rollback()
    assert not failed, "\n".join(failed)
