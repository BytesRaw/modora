// SPDX-License-Identifier: Apache-2.0
/** The status bar of a form header: the selection values as steps, the current one marked.
 * On a many2one field the steps are the records of its `domain`, in their model's order
 * (the stages of a pipeline). */

import { call } from "@modora/core";
import { StatusSteps, type Step } from "@modora/ui";
import { useQuery } from "@tanstack/react-query";
import { labelOf } from "./basic";
import type { FieldProps } from "./types";

/** More steps than a bar can show. */
const MAX_STEPS = 30;

export function StatusbarField(props: FieldProps) {
  return props.field.type === "many2one" ? <RecordSteps {...props} /> : <SelectionSteps {...props} />;
}

function SelectionSteps(props: FieldProps) {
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

function RecordSteps(props: FieldProps) {
  const { value, field, readonly, onChange, attrs, domain, context } = props;
  const model = field.relation ?? "";
  const records = useQuery({
    queryKey: ["records", model, "steps", domain, context],
    queryFn: () => call<[number, string][]>(model, "name_search", { kwargs: { name: "", domain, limit: MAX_STEPS }, context }),
    staleTime: 60_000, // the same steps for record after record
  });
  const steps: Step[] = (records.data ?? []).map(([id, name]) => ({ value: String(id), label: name }));
  // archived, or of another domain: the record's own value is always a step
  if (value?.id && !steps.some((step) => step.value === String(value.id))) steps.push({ value: String(value.id), label: String(value.display_name ?? "") });
  const clickable = Boolean(attrs.options?.clickable) && !readonly;
  return (
    <StatusSteps
      label={labelOf(props)}
      steps={steps}
      value={value?.id ? String(value.id) : null}
      onChange={clickable ? (key) => onChange({ id: Number(key), display_name: steps.find((step) => step.value === key)?.label ?? "" }) : undefined}
    />
  );
}
