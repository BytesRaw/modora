// SPDX-License-Identifier: Apache-2.0
/** Formulas of custom fields (ARCHITECTURE §6.7): written with completion, checked while they
 * are typed, with the result on a real record. */

import { call, type FieldInfo } from "@modora/core";
import { rich, t } from "@modora/i18n";
import { cx, Select, TextArea, TextInput } from "@modora/ui";
import { type ChangeEvent, type KeyboardEvent, type Ref, useEffect, useId, useRef, useState } from "react";
import { labelOf } from "./basic";
import { formatNumber, formatValue } from "./format";
import type { FieldProps } from "./types";

interface Suggestion {
  insert: string;
  label: string;
  detail: string;
  kind: "field" | "name" | "function" | "value";
}

interface Help {
  start: number;
  items: Suggestion[];
  problem: string | null;
  preview: { record: number; name: string; value: unknown; kind: string } | null;
}

/** What the field with the formula is, as `formula_help` takes it. */
export interface FormulaOptions {
  field_type?: string | null;
  relation?: string | null;
  selection?: string | null;
  live?: boolean;
  name?: string | null;
  string?: string | null;
  /** Only the way to a field of a linked record is asked for. */
  path?: boolean;
  /** It is the value of new records: a value, or a formula that reads no field. */
  default?: boolean;
}

type Box = HTMLTextAreaElement | HTMLInputElement;

const WAIT = 200;
/** A name is being typed, or one comes next: then completion opens by itself (else Ctrl+Space). */
const NAME_COMES = /(^|[.(]|^\s*=\s*|[\p{L}_][\p{L}\p{N}_]*)$/u;

/** The result of a formula in words. */
export function resultText(kind: string, value: unknown): string {
  if (value === null || value === undefined || value === "") return t("empty");
  if (kind === "boolean") return value ? t("yes") : t("no");
  if (kind === "number") return formatNumber(Number(value));
  if (kind === "date" || kind === "datetime") return formatValue({ type: kind } as FieldInfo, value);
  return String(value);
}

export function FormulaInput({ model, value, onChange, onCommit, options, label, name, placeholder, invalid, required }: {
  model: string | null;
  value: string;
  onChange: (value: string) => void;
  onCommit?: () => void;
  options: FormulaOptions;
  label: string;
  name?: string;
  placeholder?: string;
  invalid?: boolean;
  required?: boolean;
}) {
  const listId = useId();
  const area = useRef<Box>(null);
  const [cursor, setCursor] = useState<number | null>(null); // where completion was asked for
  const [help, setHelp] = useState<Help | null>(null);
  const [active, setActive] = useState(0);
  const about = JSON.stringify(options);
  const asked = useRef(0);
  useEffect(() => {
    const mine = ++asked.current;
    if (!model || (!value.trim() && cursor === null)) return setHelp(null);
    const timer = setTimeout(() => {
      call<Help>("sys.custom_field", "formula_help", { args: [model, value, cursor, JSON.parse(about)] })
        .then((found) => {
          if (asked.current !== mine) return; // something was typed since
          setHelp(found);
          setActive(0);
        })
        .catch((error) => {
          if (asked.current === mine) setHelp({ start: 0, items: [], problem: error instanceof Error ? error.message : String(error), preview: null });
        });
    }, WAIT);
    return () => clearTimeout(timer);
  }, [model, value, cursor, about]);

  const items = cursor === null ? [] : (help?.items ?? []);
  const open = items.length > 0;
  useEffect(() => {
    if (open) document.getElementById(`${listId}-${active}`)?.scrollIntoView?.({ block: "nearest" });
  }, [open, active, listId]);

  const pick = (item: Suggestion) => {
    const input = area.current;
    if (!input || !help || cursor === null) return;
    input.focus();
    // the event tells React, and the browser can undo it
    input.setRangeText(item.insert, help.start, cursor, "end");
    input.dispatchEvent(new Event("input", { bubbles: true }));
    if (item.kind === "field" || item.kind === "value") setCursor(null); // a dot, or something else, comes next
  };
  const onKeyDown = (event: KeyboardEvent<Box>) => {
    if (event.key === " " && event.ctrlKey) {
      event.preventDefault();
      return setCursor(event.currentTarget.selectionStart);
    }
    if (!open) {
      if (event.key === "Enter" && !options.default) event.preventDefault(); // a formula is one line
      return;
    }
    const moves = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (moves) {
      event.preventDefault();
      setActive((active + moves + items.length) % items.length);
    } else if ((event.key === "Enter" || event.key === "Tab") && !event.shiftKey) {
      event.preventDefault();
      pick(items[active]);
    } else if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation(); // the dialog around it stays
      setCursor(null);
    }
  };
  const box = {
    className: "md-formula-text",
    name,
    role: "combobox",
    "aria-label": label,
    "aria-autocomplete": "list" as const,
    "aria-expanded": open,
    "aria-controls": open ? listId : undefined,
    "aria-activedescendant": open ? `${listId}-${active}` : undefined,
    "aria-describedby": `${listId}-state`,
    "aria-required": required || undefined,
    placeholder,
    value,
    spellCheck: false,
    autoCapitalize: "off",
    autoCorrect: "off",
    autoComplete: "off",
    invalid: invalid || Boolean(help?.problem && !open),
    onChange: (event: ChangeEvent<Box>) => {
      const text = event.target.value;
      const at = event.target.selectionStart ?? text.length;
      onChange(text.replace(/\s*\n\s*/g, " "));
      setCursor(NAME_COMES.test(text.slice(0, at)) ? at : null);
    },
    onClick: () => setCursor(null),
    onFocus: () => {
      if (!value) setCursor(0);
    },
    onBlur: () => {
      setCursor(null);
      onCommit?.();
    },
    onKeyDown,
  };
  return (
    <div className="md-formula">
      {options.default ? (
        // what is typed may be a text of any language
        <TextInput ref={area as Ref<HTMLInputElement>} dir="auto" block {...box} />
      ) : (
        <TextArea ref={area as Ref<HTMLTextAreaElement>} dir="ltr" rows={options.path ? 1 : 2} {...box} />
      )}
      {open ? (
        <ul className="md-formula-list md-glass md-glass-float" id={listId} role="listbox" aria-label={t("What can follow")}>
          {items.map((item, index) => (
            <li
              key={`${item.kind}-${item.insert}`}
              id={`${listId}-${index}`}
              role="option"
              aria-selected={index === active}
              className={cx("md-option", index === active && "md-hot")}
              onPointerDown={(event) => event.preventDefault()}
              onPointerEnter={() => setActive(index)}
              onClick={() => pick(item)}
            >
              <span className="md-option-text">
                <span className="md-option-label">{item.label}</span>
                <span className="md-option-description">
                  {item.kind === "field" || (item.kind === "value" && item.insert !== item.label) ? <code dir="ltr">{item.insert}</code> : null} {item.detail}
                </span>
              </span>
            </li>
          ))}
        </ul>
      ) : null}
      <p id={`${listId}-state`} className={cx("md-formula-state", help?.problem && !open && "md-error")} role="status">
        {help?.problem && !open
          ? help.problem
          : help?.preview
            ? options.default
              ? rich("New records get {result}", { result: <strong>{resultText(help.preview.kind, help.preview.value)}</strong> })
              : rich("{result} for {record}", { result: <strong>{resultText(help.preview.kind, help.preview.value)}</strong>, record: help.preview.name })
            : null}
      </p>
    </div>
  );
}

const textOf = (value: unknown) => (typeof value === "string" ? value : "");

/** What the definition being edited says about its field. */
const aboutOf = (values: Record<string, unknown>): FormulaOptions => ({
  field_type: textOf(values.field_type),
  relation: textOf(values.relation) || null,
  selection: textOf(values.selection),
  live: Boolean(values.live),
  name: textOf(values.name) || null,
  string: textOf(values.string) || null,
});

/** `widget="formula"`: the formula of a custom field, (option `path`) the way to a field, or
 * (option `default`) the value of new records. */
export function FormulaField(props: FieldProps) {
  const { value, readonly, onChange, attrs, record } = props;
  const stored = textOf(value);
  const [draft, setDraft] = useState(stored);
  const typed = useRef(stored); // what this field passed on: not to be taken for a new value
  useEffect(() => {
    if (stored !== typed.current) setDraft(stored);
    typed.current = stored;
  }, [stored]);
  const commit = useRef(() => {});
  commit.current = () => {
    if (readonly || draft.trim() === stored) return;
    typed.current = draft.trim();
    onChange(draft.trim() || false);
  };
  useEffect(() => {
    const timer = setTimeout(() => commit.current(), 400);
    return () => clearTimeout(timer);
  }, [draft]);
  if (readonly || props.mode !== "form") {
    return <code dir="ltr" className={cx("md-readout", props.mode === "form" && "md-readout-field", !stored && "md-readout-empty")}>{stored}</code>;
  }
  const { values } = record;
  return (
    <FormulaInput
      model={textOf(values.model) || null}
      value={draft}
      onChange={setDraft}
      onCommit={() => commit.current()}
      options={{ ...aboutOf(values), path: Boolean(attrs.options?.path), default: Boolean(attrs.options?.default) }}
      label={labelOf(props)}
      name={props.name}
      placeholder={attrs.placeholder}
      invalid={props.invalid}
      required={props.required}
    />
  );
}

interface Guide {
  note: string;
  sections: { title: string; rows: { code: string; text: string }[] }[];
}

/** `widget="formula_guide"`, on any field of a custom field's form: all that may be written for it, as
 * a formula or as the value of new records. */
export function FormulaGuideField({ record }: FieldProps) {
  const model = textOf(record.values.model) || null;
  const { field_type, by_formula } = record.values;
  const path = field_type === "related";
  const about = JSON.stringify(path ? { path } : by_formula ? {} : { default: true, field_type: textOf(field_type) });
  const [guide, setGuide] = useState<Guide | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  useEffect(() => {
    let current = true;
    if (!model) return setGuide(null);
    call<Guide>("sys.custom_field", "formula_guide", { args: [model, JSON.parse(about)] })
      .then((found) => {
        if (!current) return;
        setGuide(found);
        setProblem(null);
      })
      .catch((error) => current && setProblem(error instanceof Error ? error.message : String(error)));
    return () => {
      current = false;
    };
  }, [model, about]);
  if (problem) return <p className="md-error" role="alert">{problem}</p>;
  if (!guide) return null;
  return (
    <div className="md-guide">
      <p className="md-guide-note">{guide.note}</p>
      <div className="md-guide-sections">
        {guide.sections.map((section) => (
          <section key={section.title} aria-label={section.title}>
            <h3 className="md-group-title">{section.title}</h3>
            <dl>
              {section.rows.map((row) => (
                <div key={row.code}>
                  <dt><code dir="ltr">{row.code}</code></dt>
                  <dd>{row.text}</dd>
                </div>
              ))}
            </dl>
          </section>
        ))}
      </div>
    </div>
  );
}

/** The fields a custom field may name: the links of `relation` to `model` (`inverse`), or those
 * to a currency. */
export function useModelFields(model: string | null, use: "inverse" | "currency", relation: string | null): [string, string][] {
  const [found, setFound] = useState<[string, string][]>([]);
  useEffect(() => {
    let current = true;
    setFound([]);
    if (model && (use === "currency" || relation)) {
      call<[string, string][]>("sys.custom_field", "fields_for", { args: [model, use, relation] })
        .then((rows) => current && setFound(rows))
        .catch(() => {});
    }
    return () => {
      current = false;
    };
  }, [model, use, relation]);
  return found;
}

/** `widget="model_field"`: a field of a model, by name (option `use`). */
export function ModelFieldField(props: FieldProps) {
  const { value, readonly, onChange, attrs, record } = props;
  const chosen = textOf(value) || null;
  const use = attrs.options?.use === "currency" ? "currency" : "inverse";
  const fields = useModelFields(textOf(record.values.model) || null, use, textOf(record.values.relation) || null);
  const label = fields.find(([name]) => name === chosen)?.[1] ?? chosen ?? "";
  if (readonly || props.mode !== "form") {
    return <span className={cx("md-readout", props.mode === "form" && "md-readout-field", !label && "md-readout-empty")}>{label}</span>;
  }
  const rows = chosen && !fields.some(([name]) => name === chosen) ? [[chosen, chosen] as [string, string], ...fields] : fields;
  return (
    <Select
      name={props.name}
      aria-label={labelOf(props)}
      value={chosen}
      placeholder={use === "currency" ? t("The usual one") : t("Choose…")}
      required={props.required}
      invalid={props.invalid}
      options={rows.map(([name, text]) => ({ value: name, label: text }))}
      onChange={(next) => onChange(next || false)}
    />
  );
}
