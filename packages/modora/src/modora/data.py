# SPDX-License-Identifier: Apache-2.0
"""Helpers for data files: records, references and calls loaded by the module loader.

A Python data file of an addon defines ``RECORDS``, a list of operations, and optionally
``NOUPDATE = True`` (load on install only, never overwrite on upgrade)::

    from modora.data import Command, record, ref

    NOUPDATE = True
    RECORDS = [
        record("group_manager", "auth.group", name="Shop / Manager",
               implied_ids=[Command.link(ref("base.group_user"))]),
        record("seq_order", "sys.sequence", name="Shop Order", code="shop.order", prefix="SO"),
    ]

External ids are ``name`` (in the current module) or ``module.name``. ``ref()`` values are
resolved to record ids when the operation runs, anywhere in the values (inside commands too).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from modora.orm.commands import Command

__all__ = [
    "Call",
    "Command",
    "Delete",
    "Format",
    "Record",
    "Ref",
    "action",
    "call",
    "delete",
    "menu",
    "record",
    "ref",
]


@dataclass(frozen=True, slots=True)
class Ref:
    """A reference to the record with external id ``xml_id``, resolved at load time."""

    xml_id: str


@dataclass(frozen=True, slots=True)
class Format:
    """The text ``text`` with ``{0}``, ``{1}`` … replaced by ``values``, references resolved:
    a view's condition on a record (``Format("industry_id == {0}", [Ref("contact.energy")])``)."""

    text: str
    values: Sequence[Any] = ()


@dataclass(frozen=True, slots=True)
class Record:
    """Create or update the record ``xml_id`` of ``model`` with ``values``."""

    xml_id: str
    model: str
    values: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Call:
    """Call ``env[model].<method>(*args, **kwargs)`` when the file is loaded, as superuser or
    ``as_user``. With a reference for ``model`` the method is that record's."""

    model: str | Ref
    method: str
    args: tuple[Any, ...] = ()
    kwargs: Mapping[str, Any] = field(default_factory=dict)
    as_user: Ref | None = None


@dataclass(frozen=True, slots=True)
class Delete:
    """Delete the record with external id ``xml_id`` (if it exists) and the external id."""

    xml_id: str


def record(
    xml_id: str, model: str, values: Mapping[str, Any] | None = None, /, **fields: Any
) -> Record:
    """Create or update a record: ``record("group_manager", "auth.group", name="Manager")``.

    Values can be given as a dict, as keyword arguments, or both (keywords win).
    """
    return Record(xml_id, model, {**(values or {}), **fields})


def ref(xml_id: str) -> Ref:
    """The id of the record with external id ``xml_id`` (``name`` or ``module.name``)."""
    return Ref(xml_id)


def call(
    model: str | Ref, method: str, /, *args: Any, as_user: Ref | None = None, **kwargs: Any
) -> Call:
    """Call a model method while loading: ``call("sys.config", "set_param", "key", "value")``,
    or press a button of a record, as the user who would:
    ``call(ref("order_1"), "action_confirm", as_user=ref("base.user_demo"))``.

    An upgrade skips the calls of files with ``NOUPDATE``, except those on a record it has just
    created because it was missing."""
    return Call(model, method, args, kwargs, as_user)


def delete(xml_id: str) -> Delete:
    """Delete a record created by an earlier version of the data (or by another module)."""
    return Delete(xml_id)


def menu(
    xml_id: str,
    name: str,
    *,
    parent: str | None = None,
    action: str | None = None,
    sequence: int = 10,
    groups: Iterable[str] = (),
    icon: str | None = None,
) -> Record:
    """A ``sys.menu`` entry; ``parent``, ``action`` and ``groups`` are external ids. The
    ``icon`` of an app (a root menu) is an SVG file of an addon's static folder,
    ``<addon>/<path>`` (``contact/icons/app.svg``)."""
    values: dict[str, Any] = {"name": name, "sequence": sequence}
    if parent:
        values["parent_id"] = Ref(parent)
    if action:
        values["action_id"] = Ref(action)
    if groups:
        values["group_ids"] = [Command.set([Ref(group) for group in groups])]
    if icon:
        values["icon"] = icon
    return Record(xml_id, "sys.menu", values)


def action(
    xml_id: str,
    name: str,
    model: str,
    *,
    views: Iterable[str] = ("list", "form"),
    view: str | None = None,
    domain: list[Any] | str | None = None,
    context: Mapping[str, Any] | str | None = None,
    target: str = "current",
    path: str | None = None,
) -> Record:
    """A window action (``sys.action``) opening ``model`` in ``views``; ``view`` is the external
    id of the first of them, for a model with several of that type, and ``path`` names it in
    web client addresses (``/web/<path>``). ``domain`` and ``context`` may be expression texts
    using ``active_id``, the record the action is opened from (a form's related-record
    button): ``domain="[('customer_id', '=', active_id)]"``."""
    values: dict[str, Any] = {
        "name": name,
        "type": "window",
        "res_model": model,
        "view_mode": ",".join(views),
        "target": target,
    }
    if view is not None:
        values["view_id"] = Ref(view)
    if domain is not None:
        values["domain"] = domain if isinstance(domain, str) else list(domain)
    if context is not None:
        values["context"] = context if isinstance(context, str) else dict(context)
    if path is not None:
        values["path"] = path
    return Record(xml_id, "sys.action", values)
