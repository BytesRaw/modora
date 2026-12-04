// SPDX-License-Identifier: Apache-2.0
/** Widgets of scalar fields. */

import { useEffect, useState } from "react";
import { formatNumber, formatValue, selectionLabel, toLocalInput, toServerDatetime } from "./format";
import type { FieldProps } from "./types";

function Text({ text }: { text: string }) {
  return <span className="md-value">{text}</span>;
}

/** Commits on blur or Enter, so typing does not call onchange per key. */
function useDraft(value: string, commit: (text: string) => void) {
  const [draft, setDraft] = useState(value);
  useEffect(() => setDraft(value), [value]);
  return {
    value: draft,
    onChange: (event: { target: { value: string } }) => setDraft(event.target.value),
    onBlur: () => {
      if (draft !== value) commit(draft);
    },
    onKeyDown: (event: { key: string }) => {
      if (event.key === "Enter" && draft !== value) commit(draft);
    },
  };
}

export function CharField(props: FieldProps) {
  const { value, readonly, onChange, attrs, field, required, name } = props;
  const draft = useDraft(value || "", (text) => onChange(text || false));
  if (readonly) return <Text text={formatValue(field, value)} />;
  return (
    <input
      className="md-input"
      name={name}
      aria-label={attrs.string ?? field.string}
      placeholder={attrs.placeholder}
      maxLength={field.size}
      required={required}
      type={attrs.options?.password ? "password" : "text"}
      {...draft}
    />
  );
}

export function TextField(props: FieldProps) {
  const { value, readonly, onChange, attrs, field, name } = props;
  const draft = useDraft(value || "", (text) => onChange(text || false));
  if (readonly) return <span className="md-value md-pre">{value || ""}</span>;
  return (
    <textarea
      className="md-input md-textarea"
      name={name}
      aria-label={attrs.string ?? field.string}
      placeholder={attrs.placeholder}
      rows={3}
      value={draft.value}
      onChange={draft.onChange}
      onBlur={draft.onBlur}
    />
  );
}

function parseNumber(text: string, integer: boolean): number | null {
  const cleaned = text.replace(/[\s,]/g, "");
  if (!cleaned) return 0;
  const number = Number(cleaned);
  if (Number.isNaN(number)) return null;
  return integer ? Math.trunc(number) : number;
}

export function NumberField(props: FieldProps) {
  const { value, readonly, onChange, field, attrs, name } = props;
  const integer = field.type === "integer";
  const digits = integer ? 0 : (field.digits?.[1] ?? 2);
  const shown = value === false || value === null || value === undefined ? "" : String(value);
  const [invalid, setInvalid] = useState(false);
  const draft = useDraft(shown, (text) => {
    const number = parseNumber(text, integer);
    setInvalid(number === null);
    if (number !== null) onChange(number);
  });
  if (readonly) {
    return <Text text={typeof value === "number" ? formatNumber(value, digits) : ""} />;
  }
  return (
    <input
      className={`md-input md-number${invalid ? " md-invalid" : ""}`}
      name={name}
      inputMode={integer ? "numeric" : "decimal"}
      aria-label={attrs.string ?? field.string}
      {...draft}
    />
  );
}

/** Hours as a number shown as a clock time: 8.5 is `08:30` (`widget="float_time"`). */
export function formatFloatTime(value: unknown): string {
  if (typeof value !== "number") return "";
  const minutes = Math.round(Math.abs(value) * 60);
  const text = `${String(Math.floor(minutes / 60)).padStart(2, "0")}:${String(minutes % 60).padStart(2, "0")}`;
  return value < 0 ? `-${text}` : text;
}

function parseFloatTime(text: string): number | null {
  const cleaned = text.trim();
  if (!cleaned) return 0;
  const clock = /^(-?)(\d{1,3}):(\d{1,2})$/.exec(cleaned);
  if (clock) {
    const hours = Number(clock[2]) + Number(clock[3]) / 60;
    return clock[1] ? -hours : hours;
  }
  const number = Number(cleaned.replace(",", "."));
  return Number.isNaN(number) ? null : number;
}

export function FloatTimeField(props: FieldProps) {
  const { value, readonly, onChange, field, attrs, name } = props;
  const [invalid, setInvalid] = useState(false);
  const draft = useDraft(formatFloatTime(value), (text) => {
    const number = parseFloatTime(text);
    setInvalid(number === null);
    if (number !== null) onChange(number);
  });
  if (readonly) return <Text text={formatFloatTime(value)} />;
  return (
    <input
      className={`md-input md-number${invalid ? " md-invalid" : ""}`}
      name={name}
      inputMode="decimal"
      placeholder="hh:mm"
      aria-label={attrs.string ?? field.string}
      {...draft}
    />
  );
}

export function BooleanField({ value, readonly, onChange, name, field, attrs }: FieldProps) {
  return (
    <input
      type="checkbox"
      className="md-checkbox"
      name={name}
      aria-label={attrs.string ?? field.string}
      checked={Boolean(value)}
      disabled={readonly}
      onChange={(event) => onChange(event.target.checked)}
    />
  );
}

export function DateField({ value, readonly, onChange, field, name, attrs }: FieldProps) {
  if (readonly) return <Text text={formatValue(field, value)} />;
  return (
    <input
      type="date"
      className="md-input"
      name={name}
      aria-label={attrs.string ?? field.string}
      value={value || ""}
      onChange={(event) => onChange(event.target.value || false)}
    />
  );
}

export function DatetimeField({ value, readonly, onChange, field, name, attrs }: FieldProps) {
  if (readonly) return <Text text={formatValue(field, value)} />;
  return (
    <input
      type="datetime-local"
      className="md-input"
      name={name}
      aria-label={attrs.string ?? field.string}
      value={value ? toLocalInput(String(value)) : ""}
      onChange={(event) => onChange(event.target.value ? toServerDatetime(event.target.value) : false)}
    />
  );
}

export function SelectionField({ value, readonly, onChange, field, required, name, attrs }: FieldProps) {
  if (readonly) return <Text text={selectionLabel(field, value)} />;
  return (
    <select
      className="md-input"
      name={name}
      aria-label={attrs.string ?? field.string}
      value={value || ""}
      onChange={(event) => onChange(event.target.value || false)}
    >
      {!required || !value ? <option value="" /> : null}
      {(field.selection ?? []).map(([key, label]) => (
        <option key={key} value={key}>
          {label}
        </option>
      ))}
    </select>
  );
}

export function BadgeField({ value, field }: FieldProps) {
  const text = field.type === "selection" ? selectionLabel(field, value) : formatValue(field, value);
  if (!text) return null;
  return <span className={`md-badge md-badge-${String(value)}`}>{text}</span>;
}

/** Stars for a selection (its keys in order) or an integer from 0 to `options.max` (3). */
export function PriorityField({ value, readonly, onChange, field, attrs }: FieldProps) {
  const keys: unknown[] =
    field.type === "selection"
      ? (field.selection ?? []).map(([key]) => key)
      : Array.from({ length: (attrs.options?.max ?? 3) + 1 }, (_, i) => i);
  const index = Math.max(0, keys.indexOf(value ?? keys[0]));
  return (
    <span className="md-priority" role="radiogroup" aria-label={attrs.string ?? field.string}>
      {keys.slice(1).map((key, i) => (
        <button
          key={String(key)}
          type="button"
          className={`md-star${i < index ? " md-star-on" : ""}`}
          disabled={readonly}
          aria-label={`${i + 1}`}
          onClick={(event) => {
            event.stopPropagation();
            onChange(index === i + 1 ? keys[0] : key);
          }}
        >
          ★
        </button>
      ))}
    </span>
  );
}

/** A drag handle for the sequence field of a list (the list view does the reordering). */
export function HandleField() {
  return (
    <span className="md-handle" aria-hidden="true">
      ⠿
    </span>
  );
}

/** HTML shown in a sandboxed frame (scripts never run); edited as source. */
export function HtmlField({ value, readonly, onChange, name, field, attrs }: FieldProps) {
  const draft = useDraft(value || "", (text) => onChange(text || false));
  if (readonly) {
    if (!value) return null;
    return <iframe className="md-html" title={field.string} sandbox="" srcDoc={String(value)} />;
  }
  return (
    <textarea
      className="md-input md-textarea"
      name={name}
      aria-label={attrs.string ?? field.string}
      rows={6}
      value={draft.value}
      onChange={draft.onChange}
      onBlur={draft.onBlur}
    />
  );
}

export function JsonField({ value, readonly, onChange, name, field }: FieldProps) {
  const text = value === null || value === undefined || value === false ? "" : JSON.stringify(value, null, 2);
  const [invalid, setInvalid] = useState(false);
  const draft = useDraft(text, (source) => {
    try {
      onChange(source ? JSON.parse(source) : null);
      setInvalid(false);
    } catch {
      setInvalid(true);
    }
  });
  if (readonly) return <span className="md-value md-pre">{text}</span>;
  return (
    <textarea
      className={`md-input md-textarea md-mono${invalid ? " md-invalid" : ""}`}
      name={name}
      aria-label={field.string}
      rows={4}
      value={draft.value}
      onChange={draft.onChange}
      onBlur={draft.onBlur}
    />
  );
}
