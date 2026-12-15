// SPDX-License-Identifier: Apache-2.0
/** The status bar of a form header: the selection values as steps, the current one marked. */

import { StatusSteps } from "@modora/ui";
import { labelOf } from "./basic";
import type { FieldProps } from "./types";

export function StatusbarField(props: FieldProps) {
  const { value, field, readonly, onChange, attrs } = props;
  const visible: string[] | undefined = attrs.options?.visible;
  const items = (field.selection ?? []).filter(([key]) => !visible || visible.includes(key) || key === value);
  const clickable = Boolean(attrs.options?.clickable) && !readonly;
  return (
    <StatusSteps
      label={labelOf(props)}
      steps={items.map(([key, label]) => ({ value: key, label }))}
      value={value || null}
      onChange={clickable ? (key) => onChange(key) : undefined}
    />
  );
}
