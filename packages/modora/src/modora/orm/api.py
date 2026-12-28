# SPDX-License-Identifier: Apache-2.0
"""Method decorators: dependencies, constraints, onchange and RPC visibility."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

__all__ = [
    "automatable",
    "batch_action",
    "batch_actions",
    "constrains",
    "depends",
    "is_automatable",
    "is_public_method",
    "model",
    "onchange",
    "private",
    "readonly",
    "tool",
    "tool_options",
]

F = Callable[..., Any]


def depends(*paths: str | Callable[[Any], list[str]]) -> Callable[[F], F]:
    """Declare the field paths a compute method reads: ``@api.depends("line_ids.subtotal")``.

    A single callable argument receives the model class at registry setup and returns the
    paths, for dependencies that vary per model (``lambda model: [model._rec_name]``).
    """

    def decorate(method: F) -> F:
        method._depends = paths  # type: ignore[attr-defined]
        return method

    return decorate


def constrains(*field_names: str) -> Callable[[F], F]:
    """Run the method after ``create``/``write`` touch one of ``field_names``.

    The method raises :class:`~modora.exceptions.ValidationError` to reject the values.
    Only plain field names are allowed (no dotted paths).
    """
    for name in field_names:
        if "." in name:
            raise ValueError(f"@constrains takes field names, not paths: {name!r}")

    def decorate(method: F) -> F:
        method._constrains = field_names  # type: ignore[attr-defined]
        return method

    return decorate


def onchange(*field_names: str) -> Callable[[F], F]:
    """Run the method on the form's in-memory record when one of ``field_names`` changes.

    The method may assign fields on ``self`` and may return
    ``{"warning": {"title": ..., "message": ...}}``.
    """

    def decorate(method: F) -> F:
        method._onchange = field_names  # type: ignore[attr-defined]
        return method

    return decorate


def model(method: F) -> F:
    """Mark a method whose ``self`` is the model, not specific records (documentation only)."""
    method._api_model = True  # type: ignore[attr-defined]
    return method


def private(method: F) -> F:
    """Never callable over RPC, even though its name does not start with ``_``."""
    method._api_private = True  # type: ignore[attr-defined]
    return method


def readonly(method: F) -> F:
    """The method does not write; RPC may run it on a read-only transaction or replica."""
    method._api_readonly = True  # type: ignore[attr-defined]
    return method


def needed(when: str) -> Callable[[F], F]:
    """For a method that a scheduled action calls: ``when`` is a method of the same model that
    returns when there is something to do next, or ``None``. Until then no job is queued, and a
    database that nobody uses can stay unloaded. It is asked at least every hour; what comes up
    sooner calls ``env["sys.cron"]._wake(model, method)``."""

    def decorate(method: F) -> F:
        method._needed = when  # type: ignore[attr-defined]
        return method

    return decorate


def automatable(method: F) -> F:
    """The method may be called without code: by inbound webhooks (``sys.webhook.inbound``)
    and automation rules, as the configured user. It is still not callable over RPC unless it
    is public."""
    method._api_automatable = True  # type: ignore[attr-defined]
    return method


def tool(confirm: bool = False, *, listed: bool = False) -> Callable[[F], F]:
    """Offer a public method to the assistant Ora as a tool. Its parameters (type hints) and
    docstring describe it to the model. ``confirm=True`` for methods with side effects (they
    change data or send something out): Ora proposes the call and the user approves it.

    The method must be public: Ora calls it through RPC's entry point, as the user. A method
    marked with :func:`model` is called on the model, any other on the records of an ``ids``
    argument Ora adds.

    ``listed=True`` is for what is needed now and then: rather than being a tool of its own,
    described in every request, the method is among the actions ``list_actions`` shows for the
    records. Those marked with :func:`readonly` run at once, the others once approved.
    """

    def decorate(method: F) -> F:
        method._api_tool = {"confirm": bool(confirm), "listed": bool(listed)}  # type: ignore[attr-defined]
        return method

    return decorate


def tool_options(model_class: type, name: str) -> dict[str, Any] | None:
    """The :func:`tool` options of method ``name`` (the closest class marking it wins), or
    ``None`` when it is not a public tool."""
    if not is_public_method(model_class, name):
        return None
    for klass in model_class.__mro__:
        options = getattr(klass.__dict__.get(name), "_api_tool", None)
        if options is not None:
            return dict(options)
    return None


def batch_action(
    string: str,
    *,
    icon: str | None = None,
    confirm: str | None = None,
    groups: str | None = None,
    access: str = "write",
    sequence: int = 10,
) -> Callable[[F], F]:
    """Offer a public method in lists, for the records the user selected.

    ``string`` is the button's label and ``icon`` its icon. ``confirm`` is a question asked
    first. Only users of ``groups`` (external ids separated by commas) who have ``access``
    (``"read"``, ``"write"``, ``"create"`` or ``"unlink"``) to the model see it; the method
    checks access itself, as every method called over RPC. It gets all the records in one call
    and may return an action to open. Lower ``sequence`` comes first.
    """
    if access not in ("read", "write", "create", "unlink"):
        raise ValueError(f"@batch_action access is read, write, create or unlink: {access!r}")
    options = {"string": string, "icon": icon, "confirm": confirm, "groups": groups,
               "access": access, "sequence": sequence}  # fmt: skip

    def decorate(method: F) -> F:
        method._api_batch_action = options  # type: ignore[attr-defined]
        return method

    return decorate


def batch_actions(model_class: type) -> dict[str, dict[str, Any]]:
    """The :func:`batch_action` options of the model's public methods, by method name (the
    closest class marking a method wins), in the order they are shown."""
    found: dict[str, dict[str, Any]] = {}
    for klass in model_class.__mro__:
        for name, attr in klass.__dict__.items():
            options = getattr(attr, "_api_batch_action", None)
            if options is not None and name not in found:
                found[name] = options
    shown = [item for item in found.items() if is_public_method(model_class, item[0])]
    return dict(sorted(shown, key=lambda item: (item[1]["sequence"], item[0])))


def is_automatable(model_class: type, name: str) -> bool:
    """Whether ``name`` is a method of ``model_class`` that a class of the model (overrides
    included) marks with :func:`automatable`."""
    if not name or name.startswith("__") or not callable(getattr(model_class, name, None)):
        return False
    return any(
        getattr(klass.__dict__.get(name), "_api_automatable", False)
        for klass in model_class.__mro__
    )


def is_public_method(model_class: type, name: str) -> bool:
    """Whether RPC may call ``name`` on records of ``model_class``.

    A public method is a plain method whose name does not start with ``_`` and that no class of
    the model (base classes included) marks with :func:`private`.
    """
    if not name or name.startswith("_"):
        return False
    found = False
    for klass in model_class.__mro__:
        attr = klass.__dict__.get(name)
        if attr is None:
            continue
        if isinstance(attr, staticmethod | classmethod | property) or not callable(attr):
            return False
        if getattr(attr, "_api_private", False):
            return False
        found = True
    return found
