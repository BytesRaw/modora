# SPDX-License-Identifier: Apache-2.0
"""Loading data files (Python ``RECORDS`` and CSV) into a database.

Each loaded record gets an external id (``sys.external_id``) so later loads update it instead
of creating a duplicate. In ``"init"`` mode (module install) every record is written. In
``"update"`` mode (module upgrade) records flagged ``noupdate`` are left as they are, and at
the end the module's records that no data file mentions any more are deleted. The password of a
user is for creating them: an upgrade never writes it again (:data:`_ONCE`).

CSV files are named after their model (``security/sys.access.csv``). The ``id`` column holds
external ids; Many2one columns hold external ids of the target; Many2many columns hold external
ids separated by spaces or commas. Empty cells mean "no value".
"""

from __future__ import annotations

import csv
import io
import logging
import runpy
from collections import defaultdict
from collections.abc import Iterable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

from modora.data import Call, Delete, Format, Record, Ref
from modora.orm.commands import Command
from modora.orm.environment import Environment
from modora.orm.models import BaseModel
from modora.tools import json as fast_json

__all__ = ["DataError", "DataLoader"]

_logger = logging.getLogger(__name__)
_TRUE = {"1", "true", "yes", "y", "on"}
_FALSE = {"", "0", "false", "no", "n", "off"}

#: Values of a data file that an upgrade leaves as they are. A password written again would undo
#: the user's own, and end their sessions with the notifications of their devices.
_ONCE: Mapping[str, tuple[str, ...]] = MappingProxyType({"auth.user": ("password",)})

Mode = Literal["init", "update"]


class DataError(ValueError):
    """A data file is invalid or one of its operations failed."""


@dataclass(slots=True)
class _Xid:
    id: int  # the sys.external_id row
    model: str
    res_id: int
    noupdate: bool


_loading: ContextVar[str | None] = ContextVar("modora.modules.loading", default=None)


def loading_module() -> str | None:
    """The module whose data files are being loaded in this context, else ``None``: for models
    that otherwise refuse to be written by code (scripts). Whoever installs a module already
    runs its Python."""
    return _loading.get()


class DataLoader:
    """Load the data files of one module; see the module docstring.

    The loader keeps the external ids it reads in memory, so references cost no query after
    the first one per module, and consecutive new records of a model are created in batches.
    """

    def __init__(self, env: Environment, module: str, mode: Mode = "init") -> None:
        self.env = env(su=True, context={**env.context, "active_test": False})
        self.module = module
        self.mode = mode
        self.seen: set[str] = set()  # names of this module's external ids loaded so far
        self._xids: dict[str, dict[str, _Xid]] = {}
        self._pending: list[
            tuple[str, str, dict[str, Any], bool]
        ] = []  # (module, name, vals, noupdate)
        self._pending_model: str | None = None
        self._pending_names: set[tuple[str, str]] = set()
        self._file: Path | None = None
        self._prefetch: dict[tuple[str, str], list[int]] = {}

    # ------------------------------------------------------------ external ids
    def _split(self, xml_id: str) -> tuple[str, str]:
        module, dot, name = xml_id.rpartition(".")
        if not dot:
            return self.module, name
        if not module or not name or "." in module:
            raise DataError(f"invalid external id {xml_id!r} (expected 'name' or 'module.name')")
        return module, name

    def _module_xids(self, module: str) -> dict[str, _Xid]:
        xids = self._xids.get(module)
        if xids is None:
            rows = self.env["sys.external_id"].search_read(
                [("module", "=", module)], ["name", "model", "res_id", "noupdate"]
            )
            xids = {
                row["name"]: _Xid(row["id"], row["model"], row["res_id"], row["noupdate"])
                for row in rows
            }
            if module == self.module and self.mode == "update":
                self._drop_stale(xids)
            self._xids[module] = xids
        return xids

    def _drop_stale(self, xids: dict[str, _Xid]) -> None:
        """Forget external ids whose record was deleted (one query per model)."""
        by_model: dict[str, list[str]] = defaultdict(list)
        for name, xid in xids.items():
            by_model[xid.model].append(name)
        stale: list[int] = []
        for model_name, names in by_model.items():
            if model_name not in self.env.registry:
                stale.extend(xids[name].id for name in names)
                continue
            ids = [xids[name].res_id for name in names]
            alive = set(self.env[model_name].browse(ids).exists()._ids)
            stale.extend(xids[name].id for name in names if xids[name].res_id not in alive)
        if stale:
            dead = set(stale)
            for name in [name for name, xid in xids.items() if xid.id in dead]:
                del xids[name]
            self.env["sys.external_id"].browse(stale).unlink()

    def _known_ids(self, module: str, model_name: str) -> list[int]:
        key = (module, model_name)
        ids = self._prefetch.get(key)
        if ids is None:
            xids = self._module_xids(module).values()
            ids = self._prefetch[key] = [xid.res_id for xid in xids if xid.model == model_name]
        return ids

    def lookup(self, xml_id: str) -> _Xid | None:
        module, name = self._split(xml_id)
        return self._module_xids(module).get(name)

    def ref_id(self, xml_id: str) -> int:
        """The record id of ``xml_id``; raises :class:`DataError` when unknown."""
        module, name = self._split(xml_id)
        if (module, name) in self._pending_names:
            self.flush()
        xid = self._module_xids(module).get(name)
        if xid is None:
            raise DataError(f"external id {module}.{name} not found")
        return xid.res_id

    def resolve(self, value: Any) -> Any:
        """``value`` with every :class:`~modora.data.Ref` replaced by its record id."""
        if isinstance(value, Ref):
            return self.ref_id(value.xml_id)
        if isinstance(value, Format):
            return value.text.format(*self.resolve(list(value.values)))
        if isinstance(value, BaseModel):
            return value
        if isinstance(value, Mapping):
            return {key: self.resolve(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.resolve(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self.resolve(item) for item in value)
        return value

    # ------------------------------------------------------------ files
    def load_file(self, path: Path) -> None:
        """Load one ``.py`` or ``.csv`` data file."""
        self._file = path
        try:
            if path.suffix == ".py":
                self._load_python(path)
            elif path.suffix == ".csv":
                self._load_csv(path)
            else:
                raise DataError("data files must be .py or .csv")
            self.flush()
        except DataError as exc:
            raise DataError(f"{path}: {exc}") from exc.__cause__
        finally:
            self._file = None

    def _load_python(self, path: Path) -> None:
        namespace = runpy.run_path(str(path), run_name=f"modora.addons.{self.module}.data")
        operations = namespace.get("RECORDS")
        if not isinstance(operations, list | tuple):
            raise DataError("a Python data file must define RECORDS, a list of operations")
        noupdate = namespace.get("NOUPDATE", False)
        if not isinstance(noupdate, bool):
            raise DataError("NOUPDATE must be True or False")
        if self.mode == "update" and noupdate:
            # only mark the records as still wanted; create the ones that are missing, with what
            # is called on them
            made: set[tuple[str, str]] = set()
            for operation in operations:
                if isinstance(operation, Record):
                    module, name = self._split(operation.xml_id)
                    if module == self.module:
                        self.seen.add(name)
                    if self.lookup(operation.xml_id) is None:
                        self.apply(operation, noupdate)
                        made.add((module, name))
                elif (
                    isinstance(operation, Call)
                    and isinstance(operation.model, Ref)
                    and self._split(operation.model.xml_id) in made
                ):
                    self.apply(operation, noupdate)
            return
        for operation in operations:
            self.apply(operation, noupdate)

    def apply(self, operation: Any, noupdate: bool = False) -> None:
        """Run one data operation."""
        try:
            if isinstance(operation, Record):
                self._record(operation, noupdate)
            elif isinstance(operation, Call):
                self.flush()
                model = self._target(operation)
                method = getattr(model, operation.method)
                method(*self.resolve(operation.args), **self.resolve(dict(operation.kwargs)))
            elif isinstance(operation, Delete):
                self.flush()
                self._delete(operation.xml_id)
            else:
                raise DataError(f"unknown data operation {operation!r}")
        except DataError as exc:
            raise DataError(f"{_label(operation)}: {exc}") from exc.__cause__
        except Exception as exc:
            raise DataError(f"{_label(operation)}: {type(exc).__name__}: {exc}") from exc

    def _target(self, operation: Call) -> BaseModel:
        """What a call is made on: a model, or one record."""
        if isinstance(operation.model, Ref):
            module, name = self._split(operation.model.xml_id)
            res_id, xid = self.resolve(operation.model), self._module_xids(module)[name]
            found = self._model(xid.model).browse(res_id)
        else:
            found = self._model(operation.model)
        if operation.as_user is None:
            return found
        return found.with_user(self.resolve(operation.as_user))

    def _model(self, model_name: str) -> BaseModel:
        if model_name not in self.env.registry:
            raise DataError(f"unknown model {model_name!r}")
        return self.env[model_name]

    def _record(self, operation: Record, noupdate: bool) -> None:
        module, name = self._split(operation.xml_id)
        model = self._model(operation.model)
        if module == self.module:
            self.seen.add(name)
        if self._pending_model != operation.model:
            self.flush()
        xid = self._module_xids(module).get(name)
        values = self.resolve(dict(operation.values))
        if xid is not None:
            if xid.model != operation.model:
                raise DataError(
                    f"external id {module}.{name} belongs to a {xid.model} record, "
                    f"not {operation.model}"
                )
            if self.mode == "update":
                if xid.noupdate:
                    return
                for once in _ONCE.get(operation.model, ()):
                    values.pop(once, None)
                if not values:
                    return
            # prefetch over the module's records of the model: the first write reads them all
            model.browse(xid.res_id).with_prefetch(self._known_ids(module, operation.model)).write(
                values
            )
            return
        if (module, name) in self._pending_names:
            raise DataError(f"external id {module}.{name} is defined twice")
        self._pending_model = operation.model
        self._pending.append((module, name, values, noupdate))
        self._pending_names.add((module, name))

    def flush(self) -> None:
        """Create the pending new records (one ``create`` call) and their external ids."""
        if not self._pending:
            return
        pending, model_name = self._pending, self._pending_model
        self._pending, self._pending_model, self._pending_names = [], None, set()
        assert model_name is not None
        try:
            records = self.env[model_name].create([values for _m, _n, values, _u in pending])
        except Exception as exc:
            names = [name if module == self.module else f"{module}.{name}"
                     for module, name, _v, _u in pending]  # fmt: skip
            label = ", ".join(names[:3]) + (f" (+{len(names) - 3} more)" if len(names) > 3 else "")
            raise DataError(f"{label}: {type(exc).__name__}: {exc}") from exc
        xid_values = [
            {"module": module, "name": name, "model": model_name, "res_id": res_id,
             "noupdate": noupdate}
            for (module, name, _values, noupdate), res_id in zip(pending, records._ids, strict=True)
        ]  # fmt: skip
        created = self.env["sys.external_id"].create(xid_values)
        for vals, xid_id in zip(xid_values, created._ids, strict=True):
            self._module_xids(vals["module"])[vals["name"]] = _Xid(
                xid_id, model_name, vals["res_id"], vals["noupdate"]
            )

    def _delete(self, xml_id: str) -> None:
        module, name = self._split(xml_id)
        xids = self._module_xids(module)
        xid = xids.pop(name, None)
        if xid is None:
            return
        if xid.model in self.env.registry:
            self.env[xid.model].browse(xid.res_id).exists().unlink()
        self.env["sys.external_id"].browse(xid.id).unlink()

    # ------------------------------------------------------------ CSV
    def _load_csv(self, path: Path) -> None:
        model_name = path.stem
        model = self._model(model_name)
        text = path.read_text(encoding="utf-8-sig")
        reader = csv.DictReader(io.StringIO(text))
        header = reader.fieldnames or []
        if "id" not in header:
            raise DataError("a CSV data file needs an 'id' column with external ids")
        unknown = [name for name in header if name != "id" and name not in model._fields]
        if unknown:
            raise DataError(f"unknown field(s) of {model_name}: {', '.join(unknown)}")
        for line, row in enumerate(reader, start=2):
            xml_id = (row.pop("id") or "").strip()
            if not xml_id:
                raise DataError(f"line {line}: empty id")
            try:
                values = {name: self._csv_value(model, name, raw) for name, raw in row.items()}
            except (DataError, ValueError) as exc:
                raise DataError(f"line {line} ({xml_id}): {exc}") from None
            self.apply(Record(xml_id, model_name, values))

    def _csv_value(self, model: BaseModel, name: str, raw: str | None) -> Any:
        field = model._fields[name]
        text = (raw or "").strip()
        kind = field.type
        if kind == "many2one":
            return Ref(text) if text else None
        if kind in ("one2many", "many2many"):
            ids = [part for part in text.replace(",", " ").split() if part]
            return [Command.set([Ref(part) for part in ids])]
        if kind == "boolean":
            lowered = text.lower()
            if lowered in _TRUE:
                return True
            if lowered in _FALSE:
                return False
            raise DataError(f"{name}: not a boolean: {raw!r}")
        if kind in ("char", "text", "html", "selection"):
            return raw or None  # whitespace is a value; only an empty cell means none
        if not text:
            return None
        if kind == "integer":
            return int(text)
        if kind in ("float", "monetary"):
            return float(text)
        if kind == "json":
            return fast_json.loads(text)
        return raw

    # ------------------------------------------------------------ end of module
    def remove_obsolete(self) -> list[str]:
        """Delete this module's records that no data file loaded (update mode); returns
        their external ids."""
        self.flush()
        xids = self._module_xids(self.module)
        obsolete = [
            name for name, xid in xids.items() if name not in self.seen and not xid.noupdate
        ]
        removed: list[str] = []
        by_model: dict[str, list[str]] = defaultdict(list)
        for name in obsolete:
            by_model[xids[name].model].append(name)
        for model_name, names in by_model.items():
            ids = [xids[name].res_id for name in names]
            try:
                with self.env.cr.savepoint():
                    if model_name in self.env.registry:
                        self.env[model_name].browse(ids).exists().unlink()
            except Exception as exc:  # keep the records; their external ids go
                _logger.warning(
                    "module %s: could not delete obsolete %s records %s: %s",
                    self.module, model_name, ids, exc,
                )  # fmt: skip
            removed.extend(f"{self.module}.{name}" for name in names)
        if obsolete:
            self.env["sys.external_id"].browse([xids[name].id for name in obsolete]).unlink()
            for name in obsolete:
                del xids[name]
        return removed


def _label(operation: Any) -> str:
    if isinstance(operation, Record | Delete):
        return operation.xml_id
    if isinstance(operation, Call):
        target = operation.model
        return f"call {target.xml_id if isinstance(target, Ref) else target}.{operation.method}"
    return repr(operation)


def load_files(
    env: Environment,
    module: str,
    files: Iterable[Path],
    mode: Mode,
    operations: Iterable[Any] = (),
) -> DataLoader:
    """Run ``operations`` (the module's views), then load ``files`` of ``module`` in order;
    returns the loader (for :meth:`remove_obsolete`)."""
    loader = DataLoader(env, module, mode)
    token = _loading.set(module)
    try:
        for operation in operations:
            loader.apply(operation)
        loader.flush()
        for path in files:
            loader.load_file(path)
    finally:
        _loading.reset(token)
    return loader
