// SPDX-License-Identifier: Apache-2.0
/** On and off (`Switch`), the check box of lists and selections (`Checkbox`) and a short
 * fixed list (`Select`, the browser's own list, so it works with every keyboard, screen
 * reader and touch screen). */

import { forwardRef, type InputHTMLAttributes, type SelectHTMLAttributes, useEffect, useRef } from "react";
import { cx } from "./cx";
import { ChevronDownIcon } from "./icons";

export interface SwitchProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "type" | "onChange"> {
  checked: boolean;
  onChange: (checked: boolean) => void;
  /** Text beside the switch; otherwise give `aria-label`. */
  label?: string;
}

export const Switch = forwardRef<HTMLInputElement, SwitchProps>(function Switch(
  { checked, onChange, label, className, disabled, ...rest },
  ref,
) {
  const control = (
    <span className={cx("md-switch", className)} data-disabled={disabled || undefined}>
      <input
        ref={ref}
        type="checkbox"
        role="switch"
        checked={checked}
        disabled={disabled}
        onChange={(event) => onChange(event.target.checked)}
        {...rest}
      />
      <span className="md-switch-knob" aria-hidden="true" />
    </span>
  );
  if (!label) return control;
  return (
    <label className="md-check-label">
      {control}
      <span>{label}</span>
    </label>
  );
});

export interface CheckboxProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "type" | "onChange"> {
  checked: boolean;
  /** Some but not all: the box of a list's header while part of the rows are chosen. */
  indeterminate?: boolean;
  onChange: (checked: boolean) => void;
  label?: string;
  /** Round, for choosing rows of a list. */
  round?: boolean;
}

export const Checkbox = forwardRef<HTMLInputElement, CheckboxProps>(function Checkbox(
  { checked, indeterminate = false, onChange, label, round = false, className, ...rest },
  forwarded,
) {
  const own = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (own.current) own.current.indeterminate = indeterminate;
  }, [indeterminate]);
  const control = (
    <span className={cx("md-tick", round && "md-tick-round", className)}>
      <input
        ref={(node) => {
          own.current = node;
          if (typeof forwarded === "function") forwarded(node);
          else if (forwarded) forwarded.current = node;
        }}
        type="checkbox"
        checked={checked}
        aria-checked={indeterminate ? "mixed" : checked}
        onChange={(event) => onChange(event.target.checked)}
        {...rest}
      />
    </span>
  );
  if (!label) return control;
  return (
    <label className="md-check-label">
      {control}
      <span>{label}</span>
    </label>
  );
});

export interface SelectOption {
  value: string;
  label: string;
  disabled?: boolean;
}

export interface SelectProps extends Omit<SelectHTMLAttributes<HTMLSelectElement>, "value" | "onChange"> {
  value: string | null;
  options: SelectOption[];
  onChange: (value: string | null) => void;
  /** The text of the empty choice; without it the list has no empty choice. */
  placeholder?: string;
  invalid?: boolean;
  block?: boolean;
}

export const Select = forwardRef<HTMLSelectElement, SelectProps>(function Select(
  { value, options, onChange, placeholder, invalid = false, block = true, className, ...rest },
  ref,
) {
  return (
    <span className={cx("md-select", !block && "md-input-inline", className)} data-invalid={invalid || undefined}>
      <select
        ref={ref}
        value={value ?? ""}
        aria-invalid={invalid || undefined}
        // A choice is made at once, and `change` tells of it. The `input` a browser sends just
        // before must not reach the form, which takes it for typing and renders: that would put
        // the list back to its old value before `change` is read.
        onInput={(event) => event.stopPropagation()}
        onChange={(event) => onChange(event.target.value || null)}
        {...rest}
      >
        {placeholder !== undefined || !value ? <option value="">{placeholder ?? ""}</option> : null}
        {options.map((option) => (
          <option key={option.value} value={option.value} disabled={option.disabled}>
            {option.label}
          </option>
        ))}
      </select>
      <ChevronDownIcon size={18} className="md-select-chevron" />
    </span>
  );
});
