// SPDX-License-Identifier: Apache-2.0
/** Text and number inputs: one line (`TextInput`) and several (`TextArea`), numbers in the
 * user's format with steps and a unit (`NumberInput`), hours and minutes (`DurationInput`).
 * Each takes a prefix, a suffix and an error text, read out with the input. */

import { locale as pageLocale, t } from "@modora/i18n";
import {
  forwardRef,
  type InputHTMLAttributes,
  type KeyboardEvent,
  type ReactNode,
  type TextareaHTMLAttributes,
  useEffect,
  useId,
  useRef,
  useState,
} from "react";
import { cx } from "./cx";

interface Decoration {
  prefix?: ReactNode;
  suffix?: ReactNode;
  /** Shown under the input and read with it; marks the input invalid. */
  error?: ReactNode;
  invalid?: boolean;
  /** Stretch to the width of the container (default true). */
  block?: boolean;
}

function Frame({
  prefix,
  suffix,
  error,
  errorId,
  invalid,
  disabled,
  readOnly,
  block = true,
  multiline = false,
  className,
  children,
}: Decoration & {
  errorId: string;
  disabled?: boolean;
  readOnly?: boolean;
  multiline?: boolean;
  className?: string;
  children: ReactNode;
}) {
  return (
    <span className={cx("md-input-wrap", !block && "md-input-inline", className)}>
      <span
        className={cx("md-input-frame", multiline && "md-input-multiline")}
        data-invalid={invalid || Boolean(error) || undefined}
        data-disabled={disabled || undefined}
        data-readonly={readOnly || undefined}
      >
        {prefix !== undefined ? <span className="md-input-affix">{prefix}</span> : null}
        {children}
        {suffix !== undefined ? <span className="md-input-affix md-input-suffix">{suffix}</span> : null}
      </span>
      {error ? (
        <span className="md-input-error" id={errorId}>
          {error}
        </span>
      ) : null}
    </span>
  );
}

export interface TextInputProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "prefix">, Decoration {}

export const TextInput = forwardRef<HTMLInputElement, TextInputProps>(function TextInput(
  { prefix, suffix, error, invalid, block, className, ...rest },
  ref,
) {
  const errorId = useId();
  const bad = invalid || Boolean(error);
  return (
    <Frame {...{ prefix, suffix, error, errorId, invalid, block, className }} disabled={rest.disabled} readOnly={rest.readOnly}>
      <input
        ref={ref}
        className="md-input-control"
        aria-invalid={bad || undefined}
        aria-describedby={error ? errorId : rest["aria-describedby"]}
        {...rest}
      />
    </Frame>
  );
});

export interface TextAreaProps extends TextareaHTMLAttributes<HTMLTextAreaElement>, Omit<Decoration, "prefix" | "suffix"> {
  mono?: boolean;
}

export const TextArea = forwardRef<HTMLTextAreaElement, TextAreaProps>(function TextArea(
  { error, invalid, block, className, mono = false, rows = 3, ...rest },
  ref,
) {
  const errorId = useId();
  const bad = invalid || Boolean(error);
  return (
    <Frame {...{ error, errorId, invalid, block, className }} multiline disabled={rest.disabled} readOnly={rest.readOnly}>
      <textarea
        ref={ref}
        rows={rows}
        className={cx("md-input-control", mono && "md-code")}
        aria-invalid={bad || undefined}
        aria-describedby={error ? errorId : rest["aria-describedby"]}
        {...rest}
      />
    </Frame>
  );
});

// ------------------------------------------------------------------ numbers

const separators = new Map<string, { group: string; decimal: string }>();

/** The group and decimal separators of a locale (`1,234.5` in English, `1.234,5` in German). */
export function numberSeparators(locale = pageLocale()): { group: string; decimal: string } {
  const key = locale;
  let found = separators.get(key);
  if (!found) {
    const parts = new Intl.NumberFormat(locale).formatToParts(12345.6);
    found = {
      group: parts.find((part) => part.type === "group")?.value ?? ",",
      decimal: parts.find((part) => part.type === "decimal")?.value ?? ".",
    };
    separators.set(key, found);
  }
  return found;
}

/** Read a number typed in the locale's format; empty text is null, anything else unreadable
 * is NaN. Without the locale's decimal mark, a group mark followed by other than three digits
 * is taken as the decimal mark (`2.5` in German is 2.5, `1.234` is 1234). */
export function parseLocaleNumber(text: string, locale = pageLocale()): number | null {
  let value = text.trim().replace(/[\s\u00a0\u202f']/g, "");
  if (!value) return null;
  const { group, decimal } = numberSeparators(locale);
  if (value.includes(decimal)) {
    value = value.split(group).join("").replace(decimal, ".");
  } else if (value.includes(group)) {
    const [head, ...rest] = value.split(group);
    value = rest.every((part) => part.length === 3) ? head + rest.join("") : rest.length === 1 ? `${head}.${rest[0]}` : value;
  }
  if (!/^[-+]?(\d+\.?\d*|\.\d+)$/.test(value)) return Number.NaN;
  return Number(value);
}

export function formatLocaleNumber(value: number, digits: number | undefined, locale = pageLocale(), most = digits): string {
  return new Intl.NumberFormat(locale, {
    minimumFractionDigits: digits ?? 0,
    maximumFractionDigits: most ?? 20,
  }).format(value);
}

export interface NumberInputProps
  extends Omit<InputHTMLAttributes<HTMLInputElement>, "value" | "onChange" | "prefix" | "step">,
    Decoration {
  value: number | null;
  /** Called with the number once the text is committed (blur, Enter, a step); null when empty. */
  onChange: (value: number | null) => void;
  digits?: number;
  /** More decimals than `digits`, where the number has them. */
  most?: number;
  integer?: boolean;
  /** The step of the arrow keys (Shift: ten times). */
  step?: number;
  locale?: string;
  /** Called when the typed text is not a number. */
  onInvalid?: () => void;
}

export const NumberInput = forwardRef<HTMLInputElement, NumberInputProps>(function NumberInput(
  { value, onChange, digits, most = digits, integer = false, step = 1, locale = pageLocale(), onInvalid, onBlur, onKeyDown, error, invalid, ...rest },
  ref,
) {
  const shown = value === null || value === undefined ? "" : formatLocaleNumber(value, integer ? 0 : digits, locale, integer ? 0 : most);
  const [text, setText] = useState(shown);
  const [bad, setBad] = useState(false);
  const typing = useRef(false); // a value that comes from elsewhere leaves what is typed alone
  useEffect(() => {
    if (!typing.current) setText(shown);
  }, [shown]);
  const commit = (raw: string) => {
    typing.current = false;
    if (raw === shown) { // nobody typed: the decimals that are not shown stay
      setBad(false);
      return;
    }
    const number = parseLocaleNumber(raw, locale);
    if (number !== null && Number.isNaN(number)) {
      setBad(true);
      onInvalid?.();
      return;
    }
    setBad(false);
    const next = number === null ? null : integer ? Math.trunc(number) : number;
    if (next !== value) onChange(next);
    else setText(shown);
  };
  const keys = (event: KeyboardEvent<HTMLInputElement>) => {
    onKeyDown?.(event);
    if (event.defaultPrevented || rest.readOnly) return;
    if (event.key === "Enter") commit(text);
    if (event.key === "ArrowUp" || event.key === "ArrowDown") {
      event.preventDefault();
      const current = parseLocaleNumber(text, locale);
      const base = current === null || Number.isNaN(current) ? 0 : current;
      const delta = (event.key === "ArrowUp" ? 1 : -1) * step * (event.shiftKey ? 10 : 1);
      const next = Math.round((base + delta) * 1e9) / 1e9;
      typing.current = false;
      setBad(false);
      onChange(next);
    }
  };
  return (
    <TextInput
      ref={ref}
      inputMode={integer ? "numeric" : "decimal"}
      className="md-numfield"
      value={text}
      error={error}
      invalid={invalid || bad}
      onChange={(event) => {
        typing.current = true;
        setText(event.target.value);
      }}
      onBlur={(event) => {
        commit(text);
        onBlur?.(event);
      }}
      onKeyDown={keys}
      {...rest}
    />
  );
});

/** Hours as a number shown as `h:mm` (8.5 is `8:30`), or as a clock (`08:30`). */
export function formatDuration(hours: number | null | undefined, clock = false): string {
  if (typeof hours !== "number" || Number.isNaN(hours)) return "";
  const minutes = Math.round(Math.abs(hours) * 60);
  const whole = String(Math.floor(minutes / 60));
  const text = `${clock ? whole.padStart(2, "0") : whole}:${String(minutes % 60).padStart(2, "0")}`;
  return hours < 0 ? `-${text}` : text;
}

/** Read `h:mm`, `1h 30m`, `90m` or a number of hours; empty is null, unreadable is NaN. */
export function parseDuration(text: string): number | null {
  const value = text.trim().toLowerCase();
  if (!value) return null;
  const clock = /^(-?)(\d{1,4}):(\d{1,2})$/.exec(value);
  if (clock) {
    const hours = Number(clock[2]) + Number(clock[3]) / 60;
    return clock[1] ? -hours : hours;
  }
  const words = /^(?:(\d+(?:[.,]\d+)?)\s*h)?\s*(?:(\d+)\s*m(?:in)?)?$/.exec(value);
  if (words && (words[1] || words[2])) {
    return Number((words[1] ?? "0").replace(",", ".")) + Number(words[2] ?? 0) / 60;
  }
  const number = Number(value.replace(",", "."));
  return Number.isNaN(number) ? Number.NaN : number;
}

export interface DurationInputProps
  extends Omit<InputHTMLAttributes<HTMLInputElement>, "value" | "onChange" | "prefix">,
    Decoration {
  value: number | null;
  onChange: (hours: number | null) => void;
  /** Minutes of the arrow keys (default 15). */
  stepMinutes?: number;
  /** Two-digit hours (`08:30`), for a time of day. */
  clock?: boolean;
}

export const DurationInput = forwardRef<HTMLInputElement, DurationInputProps>(function DurationInput(
  { value, onChange, stepMinutes = 15, clock = false, onBlur, onKeyDown, invalid, ...rest },
  ref,
) {
  const shown = formatDuration(value, clock);
  const [text, setText] = useState(shown);
  const [bad, setBad] = useState(false);
  useEffect(() => setText(shown), [shown]);
  const commit = (raw: string) => {
    if (raw === shown) { // nobody typed: the decimals that are not shown stay
      setBad(false);
      return;
    }
    const hours = parseDuration(raw);
    if (hours !== null && Number.isNaN(hours)) {
      setBad(true);
      return;
    }
    setBad(false);
    if (hours !== value) onChange(hours);
    else setText(shown);
  };
  return (
    <TextInput
      ref={ref}
      inputMode="decimal"
      placeholder={clock ? t("hh:mm") : t("h:mm")}
      className="md-numfield"
      value={text}
      invalid={invalid || bad}
      onChange={(event) => setText(event.target.value)}
      onBlur={(event) => {
        commit(text);
        onBlur?.(event);
      }}
      onKeyDown={(event) => {
        onKeyDown?.(event);
        if (event.defaultPrevented || rest.readOnly) return;
        if (event.key === "Enter") commit(text);
        if (event.key === "ArrowUp" || event.key === "ArrowDown") {
          event.preventDefault();
          const current = parseDuration(text);
          const base = current === null || Number.isNaN(current) ? 0 : current;
          const minutes = Math.round(base * 60) + (event.key === "ArrowUp" ? stepMinutes : -stepMinutes);
          onChange(Math.max(0, minutes) / 60);
        }
      }}
      {...rest}
    />
  );
});

export interface FieldProps {
  label: ReactNode;
  /** A line under the control. */
  hint?: ReactNode;
  children: ReactNode;
  className?: string;
}

/** A labelled control for forms outside views (sign-in, profile, dialogs): the label wraps the
 * control, so clicking it focuses the control and it names the control for screen readers. */
export function Field({ label, hint, children, className }: FieldProps) {
  return (
    <label className={cx("md-field", className)}>
      <span className="md-field-label">{label}</span>
      {children}
      {hint ? <span className="md-field-hint">{hint}</span> : null}
    </label>
  );
}
