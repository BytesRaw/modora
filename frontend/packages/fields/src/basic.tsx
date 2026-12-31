// SPDX-License-Identifier: Apache-2.0
/** Widgets of scalar fields, on the component library (`@modora/ui`). */

import { t } from "@modora/i18n";
import {
  Checkbox,
  DatePicker,
  DurationInput,
  ExternalIcon,
  formatDuration,
  MailIcon,
  NumberInput,
  PhoneIcon,
  RichText,
  RichTextEditor,
  Select,
  Stars,
  StatusPill,
  Switch,
  TextArea,
  TextInput,
  toneForState,
  usePhone,
} from "@modora/ui";
import { useEffect, useState } from "react";
import { decimalsOf, formatNumber, formatValue, selectionLabel, toLocalInput, toServerDatetime } from "./format";
import type { FieldProps } from "./types";

/** The name a widget is read with: the node's `string`, else the field's. */
export function labelOf({ attrs, field, name }: Pick<FieldProps, "attrs" | "field" | "name">): string {
  return attrs.string ?? field.string ?? name;
}

/** A value shown read-only; in a form it lines up with the inputs of other fields. */
function Text({ text, className, form = false }: { text: string; className?: string; form?: boolean }) {
  const classes = ["md-readout", form && "md-readout-field", !text && "md-readout-empty", className].filter(Boolean).join(" ");
  return <span className={classes} dir="auto">{text}</span>;
}

/** Commits on blur or Enter, so typing does not call onchange per key. */
function useDraft(value: string, commit: (text: string) => void, multiline = false) {
  const [draft, setDraft] = useState(value);
  useEffect(() => setDraft(value), [value]);
  return {
    value: draft,
    onChange: (event: { target: { value: string } }) => setDraft(event.target.value),
    onBlur: () => {
      if (draft !== value) commit(draft);
    },
    onKeyDown: (event: { key: string; ctrlKey?: boolean; metaKey?: boolean }) => {
      const enter = event.key === "Enter" && (!multiline || event.ctrlKey || event.metaKey);
      if (enter && draft !== value) commit(draft);
    },
  };
}

/** What a line of text is, by its widget: the keyboard a phone shows for it, and where a tap on
 * it leads. */
const KINDS = {
  email: { type: "email", keys: "email", icon: MailIcon, does: t("Write to"), href: (value: string) => `mailto:${value}` },
  phone: { type: "tel", keys: "tel", icon: PhoneIcon, does: t("Call"), href: (value: string) => `tel:${value.replace(/[^\d+*#,;]/g, "")}` },
  // only addresses of the web: a stored `javascript:` is text
  url: { type: "text", keys: "url", icon: ExternalIcon, does: t("Open"), href: (value: string) => (/^https?:\/\//i.test(value) ? value : /^[a-z][a-z0-9+.-]*:(?!\d)/i.test(value) ? null : `https://${value}`) },
} as const;

export function CharField(props: FieldProps) {
  const { value, readonly, onChange, attrs, field, required, name, invalid } = props;
  const draft = useDraft(value || "", (text) => onChange(text || false));
  const phone = usePhone();
  const kind = KINDS[(attrs.widget ?? field.type) as keyof typeof KINDS];
  const href = kind && value ? kind.href(String(value)) : null;
  const outside = kind === KINDS.url ? { target: "_blank", rel: "noopener noreferrer" } : {};
  if (readonly) {
    if (href) {
      return (
        <a dir="ltr" className={`md-readout md-readout-link${props.mode === "form" ? " md-readout-field" : ""}`} href={href} {...outside} onClick={(event) => event.stopPropagation()}>
          {value}
        </a>
      );
    }
    // a password never shows, only that there is one
    const text = attrs.options?.password && value ? "••••••••" : formatValue(field, value);
    return <Text form={props.mode === "form"} text={text} />;
  }
  return (
    <TextInput
      name={name}
      aria-label={labelOf(props)}
      aria-required={required || undefined}
      placeholder={attrs.placeholder}
      maxLength={field.size}
      required={required}
      invalid={invalid}
      type={attrs.options?.password ? "password" : (kind?.type ?? "text")}
      inputMode={kind?.keys}
      autoCapitalize={kind ? "none" : undefined}
      suffix={
        phone && href && props.mode === "form" ? (
          <a className="md-input-go" href={href} {...outside} aria-label={`${kind.does} ${value}`}>
            <kind.icon />
          </a>
        ) : undefined
      }
      autoComplete={attrs.options?.password ? "new-password" : undefined}
      {...draft}
    />
  );
}

export function TextField(props: FieldProps) {
  const { value, readonly, onChange, attrs, name, required, invalid } = props;
  const draft = useDraft(value || "", (text) => onChange(text || false), true);
  if (readonly) return <Text form={props.mode === "form"} text={value || ""} className="md-readout-pre" />;
  return (
    <TextArea
      name={name}
      aria-label={labelOf(props)}
      aria-required={required || undefined}
      placeholder={attrs.placeholder}
      rows={3}
      invalid={invalid}
      {...draft}
    />
  );
}

export function NumberField(props: FieldProps) {
  const { value, readonly, onChange, field, attrs, name, required, invalid } = props;
  const integer = field.type === "integer";
  const [digits, most] = decimalsOf(field);
  const number = typeof value === "number" ? value : null;
  if (readonly) return <Text form={props.mode === "form"} text={number === null ? "" : formatNumber(number, digits, most)} className="md-num" />;
  return (
    <NumberInput
      name={name}
      aria-label={labelOf(props)}
      aria-required={required || undefined}
      placeholder={attrs.placeholder}
      value={number}
      integer={integer}
      digits={digits}
      most={most}
      invalid={invalid}
      // an emptied number is 0, as the server stores it
      onChange={(next) => onChange(next ?? 0)}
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

export function FloatTimeField(props: FieldProps) {
  const { value, readonly, onChange, name, required, invalid } = props;
  const hours = typeof value === "number" ? value : null;
  if (readonly) return <Text form={props.mode === "form"} text={formatDuration(hours, true)} className="md-num" />;
  return (
    <DurationInput
      clock
      name={name}
      aria-label={labelOf(props)}
      aria-required={required || undefined}
      value={hours}
      invalid={invalid}
      onChange={(next) => onChange(next ?? 0)}
    />
  );
}

/** A switch in forms; a check box in lists (`widget="checkbox"` asks for the box anywhere). */
export function BooleanField(props: FieldProps) {
  const { value, readonly, onChange, name, mode, attrs } = props;
  const label = labelOf(props);
  if (mode === "list" || attrs.widget === "checkbox") {
    return <Checkbox name={name} aria-label={label} checked={Boolean(value)} disabled={readonly} onChange={onChange} />;
  }
  return <Switch name={name} aria-label={label} checked={Boolean(value)} disabled={readonly} onChange={onChange} />;
}

export function DateField(props: FieldProps) {
  const { value, readonly, onChange, field, name, attrs, invalid } = props;
  if (readonly) return <Text form={props.mode === "form"} text={formatValue(field, value)} />;
  return (
    <DatePicker
      name={name}
      label={labelOf(props)}
      placeholder={attrs.placeholder}
      value={value || null}
      invalid={invalid}
      onChange={(day) => onChange(day ?? false)}
    />
  );
}

export function DatetimeField(props: FieldProps) {
  const { value, readonly, onChange, field, name, attrs, invalid } = props;
  if (readonly) return <Text form={props.mode === "form"} text={formatValue(field, value)} />;
  const local = value ? toLocalInput(String(value)) : ""; // YYYY-MM-DDTHH:MM, the user's time
  const day = local ? local.slice(0, 10) : null;
  const time = local ? local.slice(11, 16) : null;
  const commit = (nextDay: string | null, nextTime: string | null) =>
    onChange(nextDay ? toServerDatetime(`${nextDay}T${nextTime ?? "00:00"}`) : false);
  return (
    <DatePicker
      name={name}
      label={labelOf(props)}
      placeholder={attrs.placeholder}
      withTime
      value={day}
      time={time}
      invalid={invalid}
      onChange={(nextDay, nextTime) => commit(nextDay, nextTime ?? null)}
    />
  );
}

export function SelectionField(props: FieldProps) {
  const { value, readonly, onChange, field, required, name, attrs, invalid } = props;
  if (readonly) return <Text form={props.mode === "form"} text={selectionLabel(field, value)} />;
  return (
    <Select
      name={name}
      aria-label={labelOf(props)}
      aria-required={required || undefined}
      value={value || null}
      invalid={invalid}
      // an empty choice unless the field is required and set
      placeholder={required && value ? undefined : (attrs.placeholder ?? "")}
      options={(field.selection ?? []).map(([key, label]) => ({ value: key, label }))}
      onChange={(next) => onChange(next ?? false)}
    />
  );
}

export function BadgeField(props: FieldProps) {
  const { value, field, attrs } = props;
  // a mark: shown by its name when it holds (`options.tone`: its colour)
  if (field.type === "boolean") return value ? <StatusPill label={labelOf(props)} tone={attrs.options?.tone ?? "amber"} /> : null;
  const text = field.type === "selection" ? selectionLabel(field, value) : formatValue(field, value);
  if (!text) return null;
  return <StatusPill label={text} tone={toneForState(String(value))} />;
}

/** Stars for a selection (its keys in order) or an integer from 0 to `options.max` (3). */
export function PriorityField(props: FieldProps) {
  const { value, readonly, onChange, field, attrs } = props;
  const keys: unknown[] =
    field.type === "selection"
      ? (field.selection ?? []).map(([key]) => key)
      : Array.from({ length: (attrs.options?.max ?? 3) + 1 }, (_, i) => i);
  const index = Math.max(0, keys.indexOf(value ?? keys[0]));
  return (
    // a click on a star of a list row or card does not open the record
    <span className="md-readout-inline" onClick={(event) => event.stopPropagation()}>
      <Stars
        label={labelOf(props)}
        value={index}
        max={keys.length - 1}
        disabled={readonly}
        onChange={readonly ? undefined : (n) => onChange(keys[n])}
      />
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

/** Formatted text: shown sanitized, edited with the small toolbar (the editor sanitizes too). */
export function HtmlField(props: FieldProps) {
  const { value, readonly, onChange, attrs, invalid } = props;
  if (readonly) return value ? <RichText html={String(value)} /> : <Text form={props.mode === "form"} text="" />;
  return (
    <RichTextEditor
      label={labelOf(props)}
      value={value || ""}
      placeholder={attrs.placeholder}
      invalid={invalid}
      onChange={(html) => {
        if (html !== (value || "")) onChange(html || false);
      }}
    />
  );
}

export function JsonField(props: FieldProps) {
  const { value, readonly, onChange, name, invalid } = props;
  const text = value === null || value === undefined || value === false ? "" : JSON.stringify(value, null, 2);
  const [bad, setBad] = useState(false);
  const draft = useDraft(
    text,
    (source) => {
      try {
        onChange(source ? JSON.parse(source) : null);
        setBad(false);
      } catch {
        setBad(true);
      }
    },
    true,
  );
  if (readonly) return <Text form={props.mode === "form"} text={text} className="md-readout-pre md-readout-code" />;
  return (
    <TextArea
      mono
      name={name}
      aria-label={labelOf(props)}
      rows={4}
      invalid={invalid}
      error={bad ? t("This is not valid JSON.") : undefined}
      {...draft}
    />
  );
}
