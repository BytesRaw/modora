# SPDX-License-Identifier: Apache-2.0
"""What the buttons made in the client do (ARCHITECTURE §6.6).

A button of a customization says in ``does`` what happens when it is pressed. That becomes a
``sys.action`` (:func:`action_values`), because the action is what the server checks: its
groups and its condition, each time it runs. The actions belong to the customization
(``customization_id``, ``button``) and are made again with its view extension.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from modora import _
from modora.addons.base.models.sys_automation import as_domain, check_condition
from modora.addons.studio import operations as ops
from modora.exceptions import ValidationError
from modora.orm import Environment, api
from modora.report import registry_reports

__all__ = ["action_values", "links", "protected"]

_LINKS = frozenset({"many2one", "many2many"})
_NOT_SET = frozenset({"one2many", "binary", "json"})


def protected(operations: Any) -> dict[str, Any]:
    """The parts of buttons that only somebody who may make actions decides: what those that
    change records do, for whom and on which records."""
    return {
        name: [attrs["does"], attrs.get("groups"), attrs.get("only")]
        for name, attrs in ops.buttons(operations).items()
        if attrs["does"]["kind"] == "run"
    }


def links(env: Environment, model: str) -> list[dict[str, str]]:
    """The fields of other models that point at records of ``model``, for those the user may
    read: ``{"model", "field", "label"}``."""
    found = []
    for name, cls in env.registry.models.items():
        if cls._abstract or getattr(cls, "_transient", False):
            continue
        named = [
            field for field in cls._fields.values()
            if field.type in _LINKS and field.saved and not field.private
            and field.comodel_name == model  # type: ignore[attr-defined]
        ]  # fmt: skip
        if not named or not env[name]._access_info("read")[0]:
            continue
        described = env[name].fields_get([field.name for field in named], ["string"])
        for field in named:
            if field.name in described and field.name not in ("create_uid", "write_uid"):
                label = f"{cls._description or name} ({described[field.name]['string']})"
                found.append({"model": name, "field": field.name, "label": label})
    return sorted(found, key=lambda one: one["label"].lower())


def _model(env: Environment, name: Any) -> Any:
    cls = env.registry.models.get(name)
    if cls is None or cls._abstract:
        raise ValidationError(_("there are no {value} records any more", value=name))
    return env[name]


def _run(env: Environment, model: Any, does: Mapping[str, Any]) -> dict[str, Any]:
    steps = []
    for number, step in enumerate(does["steps"], 1):
        if step["kind"] == "call_method":
            if not api.is_automatable(type(model), step["method"]):
                raise ValidationError(
                    _(
                        "{model} has no method {step} for this",
                        model=model._name,
                        step=step["method"],
                    )
                )
            steps.append({"kind": "call_method", "method": step["method"]})
        else:
            for name in step["values"]:
                field = model._fields.get(name)
                if field is None:
                    raise ValidationError(
                        _("{model} has no field {value!r}", model=model._name, value=name)
                    )
                if field.type in _NOT_SET or field.private or (field.compute and not field.inverse):
                    raise ValidationError(_("{value} cannot be set by a button", value=name))
            steps.append({"kind": "set_values", "values": dict(step["values"])})
        steps[-1]["sequence"] = number * 10
    return {"type": "server", "res_model": model._name, "run_as": does.get("run_as", "user"),
            "steps": steps}  # fmt: skip


def _open(env: Environment, model: Any, does: Mapping[str, Any]) -> dict[str, Any]:
    target = _model(env, does["model"])
    domain = as_domain(does.get("domain") or [])
    check_condition(target, domain)
    context: Any = {}
    found: Any = domain
    if link := does.get("link"):
        field = target._fields.get(link)
        if field is None or field.type not in _LINKS or field.comodel_name != model._name:
            raise ValidationError(
                _(
                    "{target} has no field {link!r} that links it here",
                    target=target._name,
                    link=link,
                )
            )
        one = field.type == "many2one"
        term = f"('{link}', '=', active_id)" if one else f"('{link}', 'in', [active_id])"
        found = f"[{', '.join([term, *map(_term, domain)])}]"
        context = f"{{'default_{link}': active_id}}" if one else {}
    return {"type": "window", "res_model": target._name, "domain": found, "context": context,
            "view_mode": does.get("views") or _views(env, target._name),
            "from_model": model._name}  # fmt: skip


def _term(term: Any) -> str:
    if isinstance(term, list | tuple) and len(term) == 3:
        return f"({ops.literal(term[0])}, {ops.literal(term[1])}, {ops.literal(term[2])})"
    return ops.literal(term)


def _views(env: Environment, model: str) -> str:
    """A list, and a board where a module made one, of the records of ``model``."""
    board = env["sys.view"].sudo().search_count(
        [("model", "=", model), ("mode", "=", "primary"), ("type", "=", "kanban")], limit=1
    )  # fmt: skip
    return "list,kanban,form" if board else "list,form"


def action_values(env: Environment, model_name: str, attrs: Mapping[str, Any]) -> dict[str, Any]:
    """The values of the action that the button with ``attrs`` is for, on records of
    ``model_name``; for a button that runs an existing one, ``{"action": id}``. Raises
    :class:`ValidationError` when that is not possible (any more)."""
    env = env(su=True)
    model, does = _model(env, model_name), attrs["does"]
    kind = does["kind"]
    if kind == "action":
        if attrs.get("groups") is not None:
            raise ValidationError(_("the groups of an action that exists are set in Settings"))
        if not env["sys.action"].browse(does["action"]).exists():
            raise ValidationError(_("its action is gone"))
        return {"action": does["action"]}
    if kind == "run":
        values = _run(env, model, does)
    elif kind == "open":
        values = _open(env, model, does)
    elif kind == "print":
        report = registry_reports(env.registry).get(does["report"])
        if report is None or report.model != model_name:
            raise ValidationError(
                _("there is no report {does} of these records", does=does["report"])
            )
        values = {"type": "report", "res_model": model_name, "report": does["report"]}
    else:
        values = {"type": "url", "url": does["url"], "from_model": model_name}
    groups: list[int] = []
    if wanted := attrs.get("groups"):
        groups = env["auth.group"].browse(wanted).exists().ids
        if not groups:  # never open to everyone instead
            raise ValidationError(_("the groups it was for are gone"))
    only = attrs.get("only")
    condition = only["when"] if isinstance(only, Mapping) else None
    if condition:
        check_condition(model, condition)
    return {**values, "name": attrs.get("string") or "Button", "groups": sorted(groups),
            "condition": condition, "confirm": attrs.get("confirm") or None}  # fmt: skip
