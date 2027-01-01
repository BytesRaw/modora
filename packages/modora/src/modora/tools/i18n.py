# SPDX-License-Identifier: Apache-2.0
"""Translations (ARCHITECTURE §9.4, PLAN P7.6).

Each addon may ship ``i18n/<lang>.po`` files (``fr.po`` serves every French variant,
``fr_CA.po`` refines it). They translate three kinds of terms, all written in English
(``en_US``, the source language) in the code:

* **code strings**: ``_("Order %s is confirmed", order.name)`` translates at once, in the
  language of the caller's ``self.env`` (else of the HTTP request); ``_for(lang, "Done")`` is
  for what somebody else will read; ``_lt("Draft")`` is a lazy
  string translated when it is shown, for module-level constants;
* **interface strings**: field labels, help texts and selection labels (``fields_get``) and the
  ``string``, ``help``, ``placeholder`` and ``confirm`` attributes of views, translated when the
  client reads them, with the catalogs of every module installed in the database;
* **data**: the values of ``translate=True`` fields of the records the addon's data files
  create (menus, actions …), copied into the database for each active language at install and
  upgrade, and by ``modora i18n import``;
* **client texts**: ``t("…")``, ``rich("…")`` and ``plural(n, "…", "…")`` in the TypeScript of an
  addon (those of the client itself are ``web``'s), sent to browsers by
  ``/web/translations/<lang>``.

``modora i18n export <module> --lang fr`` writes the module's terms to its ``.po`` file, keeping
the translations already there; ``modora i18n check --lang fr`` lists what has none.
"""

from __future__ import annotations

import ast
import io
import json
import re
import sys
import threading
from collections.abc import Iterable, Iterator, Mapping
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from modora.orm import Environment

__all__ = [
    "SOURCE_LANG",
    "LazyTranslation",
    "_",
    "_for",
    "_lt",
    "catalog",
    "client_catalog",
    "direction",
    "export_po",
    "extract_terms",
    "import_po",
    "load_record_translations",
    "registry_catalog",
    "translate",
    "translate_arch",
    "untranslated",
]

SOURCE_LANG = "en_US"
"""The language of source texts (code, views, data files) and the fallback of translations."""

_ADDON_PREFIX = "modora.addons."
VIEW_ATTRS = ("string", "help", "placeholder", "confirm")
_SKIPPED_FIELDS = {"id", "display_name", "create_uid", "create_date", "write_uid", "write_date"}
_lock = threading.Lock()
_LANG = re.compile(r"^[a-z]{2,3}(_[A-Z][a-z]{3})?(_([A-Z]{2}|[0-9]{3}))?$")
_CLIENT = "client/"
"""How the places of client texts begin in ``.po`` files (without a colon: Babel reads what follows
one as a line number, and forgets a place where it is none)."""
_TEXT = r'"(?:[^"\\\n]|\\.)*"'
_CLIENT_TEXT = re.compile(rf"(?<![\w.])(?:t|rich)\(\s*({_TEXT})")
_CLIENT_PLURAL = re.compile(rf"(?<![\w.])plural\([^\n]*?,\s*({_TEXT}),\s*({_TEXT})")

Term = str | tuple[str, str]
"""A source text, or the singular and plural one of a client text with a number."""


# ---------------------------------------------------------------- catalogs


def _addon_folder(module: str) -> Path | None:
    package = sys.modules.get(_ADDON_PREFIX + module)
    if package is None:
        try:
            from modora.modules.discovery import import_addon

            package = import_addon(module)
        except Exception:
            return None
    files = getattr(package, "__file__", None)
    return Path(files).parent if files else None


def po_files(module: str, lang: str) -> list[Path]:
    """The ``.po`` files of ``module`` for ``lang``, general first (``fr.po``, ``fr_CA.po``)."""
    folder = _addon_folder(module)
    if folder is None:
        return []
    names = [lang.split("_")[0], lang] if "_" in lang else [lang]
    return [folder / "i18n" / f"{name}.po" for name in dict.fromkeys(names)]


def _entries(path: Path) -> Iterator[tuple[Term, Any, bool]]:
    """``(source, translation, whether the client shows it)`` of a ``.po`` file (untranslated and
    fuzzy entries skipped); the translation of a pair is a tuple of plural forms."""
    from babel.messages.pofile import read_po as babel_read_po

    with path.open("rb") as handle:
        parsed = babel_read_po(handle)
    for message in parsed:
        if not message.id or message.fuzzy:
            continue
        found = message.string
        if found and (isinstance(found, str) or all(found)):
            source = message.id if isinstance(message.id, str) else tuple(message.id)
            yield source, found, any(str(at).startswith(_CLIENT) for at, _ in message.locations)  # type: ignore[misc]


def read_po(path: Path) -> dict[str, str]:
    """``{source: translation}`` of a ``.po`` file (untranslated and fuzzy entries skipped)."""
    return {source: found for source, found, _ in _entries(path) if isinstance(source, str)}


@lru_cache(maxsize=256)
def _catalog(module: str, lang: str, stamp: tuple[float, ...]) -> Mapping[str, str]:
    merged: dict[str, str] = {}
    for path in po_files(module, lang):
        if path.is_file():
            merged.update(read_po(path))
    return merged


def catalog(module: str | None, lang: str | None) -> Mapping[str, str]:
    """The translations of ``module`` into ``lang`` (reloaded when its files change)."""
    if not module or not lang or lang == SOURCE_LANG:
        return {}
    stamp = tuple(p.stat().st_mtime if p.is_file() else 0.0 for p in po_files(module, lang))
    if not any(stamp):
        return {}
    return _catalog(module, lang, stamp)


def direction(lang: str | None) -> str:
    """``rtl`` for a language written from right to left, else ``ltr``."""
    from babel import Locale, UnknownLocaleError

    try:
        return Locale.parse(lang or SOURCE_LANG).text_direction
    except (UnknownLocaleError, ValueError):
        return "ltr"


@lru_cache(maxsize=64)
def _client_catalog(
    modules: tuple[str, ...], lang: str, stamp: tuple[float, ...]
) -> dict[str, str | list[str]]:
    merged: dict[str, str | list[str]] = {}
    for module in modules:
        for path in po_files(module, lang):
            if not path.is_file():
                continue
            for source, found, client in _entries(path):
                if client:
                    pair = isinstance(source, tuple)
                    merged[source[0] if pair else source] = list(found) if pair else found
    return merged


def client_catalog(modules: Iterable[str], lang: str) -> Mapping[str, str | list[str]]:
    """What the client of a database with ``modules`` shows in ``lang``: ``{source: text}``, or
    the plural forms by the singular source."""
    if not _LANG.match(lang):
        return {}
    names = tuple(modules)
    stamp = tuple(
        p.stat().st_mtime if p.is_file() else 0.0 for name in names for p in po_files(name, lang)
    )
    return _client_catalog(names, lang, stamp) if any(stamp) else {}


def registry_catalog(registry: Any, lang: str | None) -> Mapping[str, str]:
    """The translations of every module of ``registry`` into ``lang`` (later modules win),
    kept with the registry."""
    if not lang or lang == SOURCE_LANG:
        return {}
    key = f"i18n.catalog.{lang}"
    found = registry.cache.get(key)
    if found is None:
        merged: dict[str, str] = {}
        for module in registry.modules:
            merged.update(catalog(module, lang))
        with _lock:
            found = registry.cache.setdefault(key, merged)
    return found


def translate(module: str | None, lang: str | None, source: str) -> str:
    """``source`` in ``lang`` with ``module``'s catalog (itself when untranslated)."""
    return catalog(module, lang).get(source, source)


# ---------------------------------------------------------------- code strings


def _module_of(name: str) -> str | None:
    if name.startswith(_ADDON_PREFIX):
        return name[len(_ADDON_PREFIX) :].split(".", 1)[0]
    return "base" if name.startswith("modora.") else None  # the framework's own


def _request_lang() -> str | None:
    from modora.http.request import current_request

    current = current_request.get()
    return current.context.get("lang") if current is not None else None


def _caller_lang(frame: Any) -> str | None:
    for _ in range(3):
        if frame is None:
            break
        local = frame.f_locals
        for key in ("self", "records", "env"):
            value = local.get(key)
            env = value if key == "env" else getattr(value, "env", None)
            context = getattr(env, "context", None)
            if isinstance(context, Mapping):
                return context.get("lang")
        frame = frame.f_back
    return _request_lang()


def _format(text: str, args: tuple[Any, ...], kwargs: Mapping[str, Any]) -> str:
    if args:
        return text % (args[0] if len(args) == 1 and isinstance(args[0], Mapping) else args)
    if kwargs:
        return text.format(**kwargs)
    return text


def _(source: str, *args: Any, **kwargs: Any) -> str:
    """Translate ``source`` for the caller (``%`` arguments, or ``{name}`` keywords)."""
    frame = sys._getframe(1)
    module = _module_of(frame.f_globals.get("__name__", ""))
    return _format(translate(module, _caller_lang(frame), source), args, kwargs)


def _for(lang: str | None, source: str, *args: Any, **kwargs: Any) -> str:
    """:func:`_` in the language ``lang``: that of who reads the text, when it is not the user
    whose request writes it (``_for(user.lang, "Your invitation")``)."""
    module = _module_of(sys._getframe(1).f_globals.get("__name__", ""))
    return _format(translate(module, lang, source), args, kwargs)


class LazyTranslation(str):
    """A string translated each time it is shown (``str()``, formatting), in the language of
    the current request."""

    __slots__ = ("module",)
    module: str | None

    def __new__(cls, source: str, module: str | None) -> LazyTranslation:
        value = super().__new__(cls, source)
        value.module = module
        return value

    @property
    def source(self) -> str:
        return str.__str__(self)

    def __str__(self) -> str:
        return translate(self.module, _request_lang(), self.source)

    def __format__(self, spec: str) -> str:
        return format(str(self), spec)

    def __mod__(self, values: Any) -> str:  # type: ignore[override]
        return str(self) % values


def _lt(source: str) -> LazyTranslation:
    """A lazily translated ``source``, for constants defined at import time."""
    return LazyTranslation(source, _module_of(sys._getframe(1).f_globals.get("__name__", "")))


# ---------------------------------------------------------------- interface strings


def translate_arch(node: Any, terms: Mapping[str, str]) -> Any:
    """A JSON view architecture with its interface attributes translated."""
    if not terms or not isinstance(node, dict):
        return node
    attrs = node.get("attrs") or {}
    changed = {
        key: terms.get(value, value) if key in VIEW_ATTRS and isinstance(value, str) else value
        for key, value in attrs.items()
    }
    return {
        **node,
        "attrs": changed,
        "children": [translate_arch(child, terms) for child in node.get("children") or []],
    }


# ---------------------------------------------------------------- extraction


# calls with a text for people: its place among the arguments, and the keywords of others
_CALLS: dict[str, tuple[int, tuple[str, ...]]] = {
    "Constraint": (1, ()), "Guard": (2, ()), "batch_action": (0, ("string", "confirm")),
}  # fmt: skip


def _code_terms(folder: Path, skipped: str = "tests") -> dict[Term, list[str]]:
    terms: dict[Term, list[str]] = {}
    for path in sorted(folder.rglob("*.py")):
        parts = path.relative_to(folder).parts
        if {"tests", skipped} & set(parts) or path.name == "__manifest__.py":
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        where = f"code:{path.relative_to(folder).as_posix()}"
        constants = {
            target.id: node.value
            for node in tree.body if isinstance(node, ast.Assign)
            for target in node.targets if isinstance(target, ast.Name)
        }  # fmt: skip
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):  # the message of a constraint, the name of an action
                called = getattr(node.func, "attr", getattr(node.func, "id", ""))
                texts = [given.value for given in node.keywords if given.arg in
                         ("message", *_CALLS.get(called, (0, ()))[1])]  # fmt: skip
                if called in _CALLS:
                    texts += node.args[_CALLS[called][0] :][:1]
                for text in texts:
                    text = constants.get(text.id, text) if isinstance(text, ast.Name) else text
                    value = getattr(text, "value", None)
                    if isinstance(value, str):
                        terms.setdefault(value, []).append(where)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                at = {"_": 0, "_lt": 0, "_for": 1}.get(node.func.id)
                if at is None or len(node.args) <= at:
                    continue
                value = getattr(node.args[at], "value", None)
                if isinstance(node.args[at], ast.Constant) and isinstance(value, str):
                    terms.setdefault(value, []).append(where)
    return terms


def _client_sources(module: str, folder: Path) -> Iterator[tuple[Path, Path]]:
    """The folders with the TypeScript of a module, and what their places are named after."""
    if module == "web":
        from modora.cli.webclient import checkout_frontend

        frontend = checkout_frontend()  # only a checkout has it: the wheel has what was built
        if frontend is not None:
            for name in ("packages", "apps/web/src"):
                yield frontend / name, frontend
    else:
        yield folder, folder


def _client_terms(module: str, folder: Path, terms: dict[Term, list[str]]) -> None:
    for root, base in _client_sources(module, folder):
        for path in sorted(root.rglob("*.ts*")):
            parts = set(path.relative_to(base).parts)
            if parts & {"node_modules", "test", "tests", "dist", "gallery", "i18n"}:
                continue
            if path.suffix not in (".ts", ".tsx"):
                continue
            text = path.read_text(encoding="utf-8")
            where = f"{_CLIENT}{path.relative_to(base).as_posix()}"
            for match in _CLIENT_TEXT.finditer(text):
                terms.setdefault(json.loads(match[1]), []).append(where)
            for match in _CLIENT_PLURAL.finditer(text):
                pair = (json.loads(match[1]), json.loads(match[2]))
                terms.setdefault(pair, []).append(where)


def _arch_terms(node: Any, where: str, terms: dict[Term, list[str]]) -> None:
    if not isinstance(node, dict):
        return
    for key, value in (node.get("attrs") or {}).items():
        if key in VIEW_ATTRS and isinstance(value, str) and value.strip():
            terms.setdefault(value, []).append(where)
    for child in node.get("children") or []:
        _arch_terms(child, where, terms)


def extract_terms(env: Environment, module: str) -> dict[Term, list[str]]:
    """The translatable terms of ``module`` → where they occur (code, client, views, fields,
    data). ``base`` has those of the framework too."""
    from modora.modules.manifest import load_manifest

    folder = _addon_folder(module)
    terms: dict[Term, list[str]] = _code_terms(folder) if folder is not None else {}
    if folder is not None:
        _client_terms(module, folder, terms)
        connects = load_manifest(folder)
        if connects.connects:  # shown on the page of connections, also before it is installed
            for text in (connects.title, connects.connects):
                terms.setdefault(text, []).append("manifest")
    if module == "base":
        for source, places in _code_terms(Path(__file__).parents[1], "addons").items():
            terms.setdefault(source, []).extend(places)
    registry = env.registry
    for definition in registry.views.values():
        if definition.module == module:
            _arch_terms(definition.build(env).to_json(), f"view:{definition.xml_id}", terms)
    for model_name, cls in registry.items():
        for name, field in cls._fields.items():
            if field.module != module or name in _SKIPPED_FIELDS:
                continue
            where = f"field:{model_name}.{name}"
            for text in (field.string, field.help):
                if text:
                    terms.setdefault(text, []).append(where)
            if field.type == "selection" and isinstance(getattr(field, "selection", None), list):
                for _key, label in field.selection:  # type: ignore[attr-defined]
                    terms.setdefault(str(label), []).append(where)
    for model_name, record_id, xml_id in _module_records(env, module):
        cls = registry[model_name]
        translated = [n for n, f in cls._fields.items() if f.translate and f.column]
        if not translated or cls._own_translations:
            continue
        record = env[model_name].with_context(lang=SOURCE_LANG).browse(record_id).exists()
        for name in translated:
            if record and record[name]:
                terms.setdefault(record[name], []).append(f"model:{model_name},{name}:{xml_id}")
    return terms


def _module_records(env: Environment, module: str) -> list[tuple[str, int, str]]:
    if "sys.external_id" not in env.registry:
        return []
    rows = env(su=True)["sys.external_id"].search_read(
        [("module", "=", module)], ["model", "res_id", "name"]
    )
    return [(r["model"], r["res_id"], f"{module}.{r['name']}") for r in rows if r["model"] in env]


def export_po(env: Environment, module: str, lang: str, target: Path | None = None) -> Path:
    """Write the terms of ``module`` to ``i18n/<lang>.po`` (or ``target``), keeping the
    translations the file already has; returns the file."""
    from babel.messages.catalog import Catalog
    from babel.messages.pofile import write_po

    folder = _addon_folder(module)
    if target is None:
        if folder is None:
            raise ValueError(f"module {module!r} not found")
        target = folder / "i18n" / f"{lang}.po"
    existing = {s: found for s, found, _ in _entries(target)} if target.is_file() else {}
    po = Catalog(
        locale=lang, project=module, fuzzy=False,
        header_comment=f"# Translations of the {module} module ({lang}).\n#",
    )  # fmt: skip
    forms = po.num_plurals
    for source, places in sorted(
        extract_terms(env, module).items(),
        key=lambda term: term[0] if isinstance(term[0], str) else term[0][0],
    ):
        locations: list[Any] = [(place, None) for place in dict.fromkeys(places)]
        found = existing.get(source, "" if isinstance(source, str) else ("",) * forms)
        po.add(source, found, locations=locations)
    target.parent.mkdir(parents=True, exist_ok=True)
    buffer = io.BytesIO()
    write_po(buffer, po, width=100, omit_header=False)
    # without what changes at every export, and placeholders for names
    lines = [
        line
        for line in buffer.getvalue().splitlines(keepends=True)
        if not line.startswith((b'"POT-Creation', b'"PO-Revision', b'"Last-Tr', b'"Language-Team'))
    ]
    target.write_bytes(b"".join(lines))
    return target


def untranslated(env: Environment, module: str, lang: str) -> dict[Term, list[str]]:
    """The terms of ``module`` without a translation into ``lang`` → where they occur."""
    known = {s for p in po_files(module, lang) if p.is_file() for s, _found, _ in _entries(p)}
    return {
        source: places
        for source, places in extract_terms(env, module).items()
        if source not in known and any(c.isalpha() for c in "".join(source))
    }


def load_record_translations(
    env: Environment, module: str, langs: Iterable[str], terms: Mapping[str, str] | None = None
) -> int:
    """Copy the translations of ``module``'s data records (``translate=True`` fields) for
    ``langs`` from its ``.po`` files (or ``terms``) into the database; returns how many values
    changed."""
    records = _module_records(env, module)
    changed = 0
    su = env(su=True)
    for lang in langs:
        if lang == SOURCE_LANG:
            continue
        found = terms if terms is not None else catalog(module, lang)
        if not found:
            continue
        for model_name, record_id, _xml_id in records:
            cls = env.registry[model_name]
            translated = [n for n, f in cls._fields.items() if f.translate and f.column]
            if not translated:
                continue
            source = su[model_name].with_context(lang=SOURCE_LANG).browse(record_id).exists()
            if not source:
                continue
            target = source.with_context(lang=lang)
            values = {
                name: found[source[name]]
                for name in translated
                if source[name] in found and target[name] != found[source[name]]
            }
            if values:
                target.write(values)
                changed += len(values)
    return changed


def import_po(env: Environment, module: str, lang: str, path: Path | None = None) -> int:
    """Load a ``.po`` file (default: the module's own) into ``module``'s data records."""
    terms = read_po(path) if path is not None else dict(catalog(module, lang))
    return load_record_translations(env, module, [lang], terms)
