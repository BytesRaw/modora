// SPDX-License-Identifier: Apache-2.0
/** The status bar of a form header: the selection values, the current one highlighted. */

import type { FieldProps } from "./types";

export function StatusbarField({ value, field, readonly, onChange, attrs }: FieldProps) {
  const visible: string[] | undefined = attrs.options?.visible;
  const items = (field.selection ?? []).filter(([key]) => !visible || visible.includes(key) || key === value);
  const clickable = Boolean(attrs.options?.clickable) && !readonly;
  return (
    <ol className="md-statusbar" aria-label={attrs.string ?? field.string}>
      {items.map(([key, label]) => (
        <li key={key} aria-current={key === value ? "step" : undefined} className={key === value ? "md-current" : undefined}>
          {clickable ? (
            <button type="button" onClick={() => onChange(key)}>
              {label}
            </button>
          ) : (
            label
          )}
        </li>
      ))}
    </ol>
  );
}
