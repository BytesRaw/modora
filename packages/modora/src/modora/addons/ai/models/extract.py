# SPDX-License-Identifier: Apache-2.0
# pyright: reportAttributeAccessIssue=false
"""Ora on many records at once (PLAN P12.7): extract values, classify, summarise.

:meth:`AiExtract._run` reads the source fields of the records with the current user's rights
(fields the assistant may not see are refused), sends them to the model in batches, one call
per batch, asks for a JSON object per record and checks each against the JSON Schema before
returning it. Every call is an ``ai.run``: budgets are checked first and usage is recorded.

``records.ai_extract(schema, sources)`` is the entry point for code; the ``ai`` action of
automation rules (:class:`AutomationActionAi`) classifies records into a field, fills fields,
or summarises them into a note or a field, as the user the action runs as.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

import msgspec

from modora import _, ui, view
from modora.addons.ai.tools import check_paths
from modora.ai import Message, ProviderError, Request
from modora.ai.schema import errors as schema_errors
from modora.ai.types import parse_json_object
from modora.exceptions import UserError, ValidationError
from modora.orm import api, fields, models
from modora.tools.html import html_to_text

#: Records per call to the model.
BATCH = 25
#: Characters of one source value sent at most.
MAX_VALUE = 4_000
#: Characters of the records of one call at most (a batch is cut earlier if needed).
MAX_BATCH_TEXT = 60_000
SYSTEM = (
    "You read business records and answer for each of them with values matching the JSON "
    'Schema. Answer with a JSON object {"results": [...]} holding one object per record, '
    'with the record\'s "id". Use null for values a record does not give.'
)
_FILLABLE = {
    "char": {"type": "string"},
    "text": {"type": "string"},
    "html": {"type": "string"},
    "integer": {"type": "integer"},
    "float": {"type": "number"},
    "monetary": {"type": "number"},
    "boolean": {"type": "boolean"},
    "date": {"type": "string", "format": "date"},
}


@dataclass(slots=True)
class Extracted:
    """The outcome of a run: valid ``values`` by record id, ``errors`` (an invalid or missing
    answer) by record id, and why it ``stopped`` early (a budget used up, a provider error)."""

    values: dict[int, dict[str, Any]] = field(default_factory=dict)
    errors: dict[int, str] = field(default_factory=dict)
    stopped: str | None = None
    calls: int = 0


def field_schema(model: Any, name: str, *, nullable: bool = True) -> dict[str, Any]:
    """The JSON Schema of a value Ora may write into field ``name``."""
    field_ = model._fields.get(name)
    if field_ is None:
        raise ValidationError(_("{model} has no field {value!r}.", model=model._name, value=name))
    if field_.type == "selection":
        choices = [key for key, _label in field_.get_values(model)]
        labels = "; ".join(f"{key}: {label}" for key, label in field_.get_values(model))
        schema: dict[str, Any] = {"type": "string", "enum": choices,
                                  "description": f"{field_.string}. One of {labels}."}  # fmt: skip
    elif field_.type in _FILLABLE:
        schema = {**_FILLABLE[field_.type], "description": field_.string or name}
        if field_.type == "char" and getattr(field_, "size", None):
            schema["maxLength"] = field_.size
    else:
        raise ValidationError(
            _("Ora cannot fill {type} fields such as {value}.", type=field_.type, value=name)
        )
    if field_.help:
        schema["description"] += f" {field_.help}"
    if nullable:
        schema["type"] = [schema["type"], "null"]
        if "enum" in schema:
            schema["enum"] = [*schema["enum"], None]
    return schema


def schema_of(schema: Any) -> dict[str, Any]:
    """A JSON Schema object from a mapping or a :class:`msgspec.Struct` type."""
    if isinstance(schema, type) and issubclass(schema, msgspec.Struct):
        generated = msgspec.json.schema(schema)
        definitions = generated.get("$defs", {})
        schema = definitions.get(schema.__name__, generated)
    if not isinstance(schema, Mapping) or schema.get("type") != "object":
        raise UserError(_("Describe one record's answer as a JSON Schema object."))
    return dict(schema)


def names_of(text: str | Iterable[str] | None) -> list[str]:
    if text is None:
        return []
    parts = text.split(",") if isinstance(text, str) else list(text)
    return [part.strip() for part in parts if part and part.strip()]


class AiExtract(models.AbstractModel):
    _name = "ai.extract"
    _description = "Ora on many records"

    @api.model
    @api.private
    def _run(self, records: Any, schema: Any, sources: Iterable[str] | None = None, *,
             instructions: str | None = None, purpose: str = "extract",
             batch_size: int = BATCH, llm: Any = None) -> Extracted:  # fmt: skip
        """Ask the model about ``records`` in batches; see the module docstring."""
        schema = schema_of(schema)
        result = Extracted()
        if not records:
            return result
        names = names_of(sources) or [records._rec_name or "display_name"]
        check_paths(records, names)
        llm = llm or self.env["ai.llm"]._for_purpose("fast")
        rows = self._source_rows(records, names)
        item_schema = {
            "type": "object",
            "properties": {"id": {"type": "integer"}, **(schema.get("properties") or {})},
            "required": ["id", *[n for n in schema.get("required") or () if n != "id"]],
        }
        output_schema = {"type": "object", "required": ["results"],
                         "properties": {"results": {"type": "array", "items": item_schema}}}  # fmt: skip
        for batch in _batches(rows, max(1, min(batch_size, 200))):
            ids = [row["id"] for row in batch]
            text = "\n".join(json.dumps(row, ensure_ascii=False, default=str) for row in batch)
            question = (
                f"{instructions.strip()}\n\n" if instructions and instructions.strip() else ""
            )
            request = Request(
                "", [Message.user(f"{question}Records (JSON lines):\n{text}")], system=SYSTEM,
                output_schema=output_schema, max_tokens=min(16_384, 400 + 300 * len(batch)),
            )  # fmt: skip
            try:
                response = llm._complete(request, purpose=purpose)
            except (UserError, ProviderError) as exc:
                result.stopped = str(exc)
                break
            result.calls += 1
            output = response.output
            if output is None:
                output = parse_json_object(response.message.text)
            self._collect(output, ids, schema, result)
        return result

    @api.model
    @api.private
    def _source_rows(self, records: Any, names: list[str]) -> list[dict[str, Any]]:
        """The source values of ``records`` as the current user reads them, as plain text."""
        spec: dict[str, Any] = {}
        for name in names:
            field_ = records._fields.get(name)
            if field_ is not None and field_.relational:
                spec[name] = {"fields": {"display_name": {}}, **(
                    {} if field_.type == "many2one" else {"limit": 20})}  # fmt: skip
            else:
                spec[name] = {}
        rows = []
        for raw in records.read_spec(spec):
            row: dict[str, Any] = {"id": raw["id"]}
            for name in names:
                value = raw.get(name)
                field_ = records._fields.get(name)
                if isinstance(value, dict):
                    value = value.get("display_name")
                elif isinstance(value, list):
                    value = [item.get("display_name") for item in value if isinstance(item, dict)]
                elif field_ is not None and field_.type == "html" and isinstance(value, str):
                    value = html_to_text(value)
                if isinstance(value, str) and len(value) > MAX_VALUE:
                    value = value[:MAX_VALUE] + "…"
                if value not in (None, False, "", []):
                    row[name] = value
            rows.append(row)
        return rows

    @api.model
    @api.private
    def _collect(self, output: Any, ids: list[int], schema: dict[str, Any],
                 result: Extracted) -> None:  # fmt: skip
        answered: set[int] = set()
        items = output.get("results") if isinstance(output, dict) else None
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict) or item.get("id") not in ids:
                continue
            record_id = item["id"]
            values = {k: v for k, v in item.items() if k != "id"}
            problems = schema_errors(values, schema)
            answered.add(record_id)
            if problems:
                result.errors[record_id] = "; ".join(problems[:3])
            else:
                result.values[record_id] = values
        for record_id in ids:
            if record_id not in answered:
                result.errors[record_id] = "no answer for this record"


def _batches(rows: list[dict[str, Any]], size: int) -> Iterable[list[dict[str, Any]]]:
    batch: list[dict[str, Any]] = []
    length = 0
    for row in rows:
        row_length = len(json.dumps(row, default=str))
        if batch and (len(batch) >= size or length + row_length > MAX_BATCH_TEXT):
            yield batch
            batch, length = [], 0
        batch.append(row)
        length += row_length
    if batch:
        yield batch


# ---------------------------------------------------------------- automation rules
TASKS = [
    ("classify", "Classify into a field"),
    ("extract", "Fill fields"),
    ("summarise", "Summarise"),
]


class AutomationActionAi(models.Model):
    _inherit = "sys.automation_action"

    kind = fields.Selection(selection_add=[("ai", "Ask Ora")])
    ai_task = fields.Selection(TASKS, string="Task", default="classify")
    ai_prompt = fields.Text("Instructions", help="What Ora should do, in your words.")
    ai_sources = fields.Char("Read fields", help="Comma-separated fields Ora reads, e.g. "
                             "subject, body. Empty: the record's name.")  # fmt: skip
    ai_targets = fields.Char(
        "Fields to fill",
        help="Classify: one selection or boolean field. Fill: comma-separated fields. "
        "Summarise: a text field, or empty to post the summary as a note.",
    )
    ai_user_id = fields.Many2one(
        "auth.user", "Run as", ondelete="restrict", default=lambda self: self.env.uid,
        help="Ora reads and writes with this user's rights, within the user's AI budget.",
    )  # fmt: skip
    ai_batch_size = fields.Integer("Records per request", default=BATCH)

    def _describe(self) -> str:
        if self.kind == "ai":
            task = dict(TASKS).get(self.ai_task or "", "")
            return f"Ora: {task} {self.ai_targets or ''}".strip()
        return super()._describe()

    def _check_kind(self) -> None:
        if self.kind != "ai":
            return super()._check_kind()
        model_name = self.model
        if model_name not in self.env.registry:
            return None
        model = self.env[model_name]
        if not self.ai_user_id:
            raise ValidationError(_("Choose the user Ora runs as."))
        if self.ai_batch_size < 1 or self.ai_batch_size > 200:
            raise ValidationError(_("Send 1 to 200 records per request."))
        try:
            check_paths(model, names_of(self.ai_sources))
        except UserError as exc:
            raise ValidationError(str(exc)) from None
        targets = names_of(self.ai_targets)
        if self.ai_task == "classify":
            if len(targets) != 1:
                raise ValidationError(_("Classify into exactly one field."))
            field_ = model._fields.get(targets[0])
            if field_ is None or field_.type not in ("selection", "boolean"):
                raise ValidationError(_("Classify into a selection or boolean field."))
        elif self.ai_task == "extract":
            if not targets:
                raise ValidationError(_("Name the fields Ora fills."))
        elif not targets and not hasattr(model, "message_post"):
            raise ValidationError(
                _("{model_name} records have no notes: name a text field.", model_name=model_name)
            )
        for name in targets:
            field_schema(model, name)  # raises for fields Ora cannot fill
            if model._fields[name].compute and not model._fields[name].inverse:
                raise ValidationError(_("{value} is computed: Ora cannot fill it.", value=name))
        return None

    def _apply(self, records: Any) -> str | None:
        if self.kind != "ai" or not records:
            return super()._apply(records)
        env = records.env(user=self.ai_user_id.id, su=False)
        model = env[records._name]
        mine = model.search([("id", "in", records.ids)], order="id") if model._access_info(
            "read")[0] else model  # fmt: skip
        if not mine:
            return _("Ora: {name} may read none of these records.", name=self.ai_user_id.name)
        targets = names_of(self.ai_targets)
        task = self.ai_task or "classify"
        prompt = (self.ai_prompt or "").strip()
        if task == "classify":
            target = targets[0]
            schema = {"type": "object", "required": [target],
                      "properties": {target: field_schema(mine, target, nullable=False)}}  # fmt: skip
            prompt = prompt or f"Choose the {mine._fields[target].string.lower()} of each record."
        elif task == "extract":
            schema = {"type": "object", "required": targets,
                      "properties": {n: field_schema(mine, n) for n in targets}}  # fmt: skip
            prompt = prompt or "Fill the fields from what each record says."
        else:
            schema = {"type": "object", "required": ["summary"],
                      "properties": {"summary": {"type": "string", "maxLength": 2_000}}}  # fmt: skip
            prompt = prompt or "Summarise each record in two or three sentences."
        result = env["ai.extract"]._run(
            mine, schema, names_of(self.ai_sources), instructions=prompt,
            purpose="automation", batch_size=self.ai_batch_size or BATCH,
        )  # fmt: skip
        self._write_results(mine, task, targets, result)
        notes = []
        if result.errors:
            notes.append(_("Ora gave no valid answer for {count} record(s):", count=len(result.errors))
                         + " " + ", ".join(f"{i} ({e})" for i, e in list(result.errors.items())[:5]))  # fmt: skip
        if result.stopped:
            left = len(mine) - len(result.values) - len(result.errors)
            notes.append(
                _(
                    "Ora stopped with {left} record(s) left: {reason}",
                    left=left,
                    reason=result.stopped,
                )
            )
        return "\n".join(notes) or None

    @api.private
    def _write_results(self, records: Any, task: str, targets: list[str],
                       result: Extracted) -> None:  # fmt: skip
        """Write the answers, one ``write`` per distinct set of values (classes share one)."""
        if task == "summarise":
            if targets:
                groups: dict[str, list[int]] = defaultdict(list)
                for record_id, values in result.values.items():
                    groups[values["summary"]].append(record_id)
                for summary, ids in groups.items():
                    records.browse(ids).write({targets[0]: summary})
            else:
                for record in records.browse(list(result.values)):
                    record.message_post(body=result.values[record.id]["summary"],
                                        message_type="note")  # fmt: skip
            return
        grouped: dict[str, tuple[dict[str, Any], list[int]]] = {}
        for record_id, values in result.values.items():
            written = {k: v for k, v in values.items() if k in targets and v is not None}
            if not written:
                continue
            key = json.dumps(written, sort_keys=True, default=str)
            grouped.setdefault(key, (written, []))[1].append(record_id)
        for written, ids in grouped.values():
            records.browse(ids).write(written)

    @view(id="automation_action_form_ai", inherit_id="base.automation_action_form")
    def _view_form_ai(self) -> Any:
        return ui.inherit(
            ui.inside(
                ui.group(name="settings"),
                ui.field("ai_task", invisible="kind != 'ai'"),
                ui.field("ai_prompt", invisible="kind != 'ai'"),
                ui.field("ai_sources", invisible="kind != 'ai'"),
                ui.field("ai_targets", invisible="kind != 'ai'"),
                ui.field("ai_user_id", invisible="kind != 'ai'"),
                ui.field("ai_batch_size", invisible="kind != 'ai'"),
            )
        )


def _step_columns() -> list[Any]:
    """The columns of *Ask Ora* in the steps of a rule or an action."""
    return [
        ui.field("ai_task", invisible="kind != 'ai'"),
        ui.field("ai_sources", invisible="kind != 'ai'"),
        ui.field("ai_targets", invisible="kind != 'ai'"),
        ui.field("ai_user_id", invisible="kind != 'ai'"),
    ]


class AutomationRuleAi(models.Model):
    _inherit = "sys.automation_rule"

    @view(id="automation_rule_form_ai", inherit_id="base.automation_rule_form")
    def _view_rule_form_ai(self) -> Any:
        steps = ui.xpath("//page[@name='actions']//list", position="inside")
        return ui.inherit(steps(*_step_columns()))


class ActionAi(models.Model):
    _inherit = "sys.action"

    @view(id="action_form_ai", inherit_id="base.action_form")
    def _view_action_form_ai(self) -> Any:
        steps = ui.xpath("//page[@name='steps']//list", position="inside")
        return ui.inherit(steps(*_step_columns()))
