# SPDX-License-Identifier: Apache-2.0
"""Domains typed by people (a stage's condition, a rule's records)."""

from __future__ import annotations

from typing import Any

from modora import _
from modora.exceptions import ValidationError
from modora.tools.expr import ExpressionError, safe_eval


def read_domain(env: Any, text: str | None) -> list[Any]:
    """The domain in ``text``, evaluated like an access rule's (``uid``, ``user``,
    ``company_ids``…); an empty text is the empty domain."""
    if not text or not text.strip():
        return []
    domain = safe_eval(text, env["sys.access"].sudo()._eval_names(env.uid))
    if not isinstance(domain, list | tuple):
        raise ValueError("a domain is a list")
    return list(domain)


def check_domains(records: Any, field: str, model: str = "crm.deal") -> None:
    """Raise a ValidationError that names the record whose ``field`` is not a domain on
    ``model``."""
    for record in records:
        if not record[field]:
            continue
        try:
            domain = read_domain(records.env, record[field])
            records.env[model].sudo().search_count(domain, limit=1)
        except (ExpressionError, ValueError, KeyError) as exc:
            raise ValidationError(
                _(
                    "{record}: this is not a domain of {model} ({exc}).",
                    record=record.display_name,
                    model=model,
                    exc=exc,
                )
            ) from None
