// SPDX-License-Identifier: Apache-2.0
/** One field node of a view: widget lookup, modifiers, domain and context. */

import { type ArchNode, type Fields, registry } from "@modora/core";
import { evalAttr, evalFlag, type Scope } from "@modora/expr";
import { attrsOf, type FieldProps, type RecordLink, showsLines, widgetFor } from "@modora/fields";
import { type ComponentType, useMemo, useSyncExternalStore } from "react";
import { subviewsOf } from "./arch";

/** Re-render when addons register widgets after the first render. */
export function useWidgets(): number {
  return useSyncExternalStore(registry.fields.subscribe, registry.fields.snapshot);
}

export function Field(props: {
  node: ArchNode;
  model: string;
  id: number | null;
  values: Record<string, any>;
  fields: Fields;
  models: Record<string, Fields>;
  scope: Scope;
  mode: "form" | "list" | "kanban";
  readonly?: boolean;
  invalid?: boolean;
  /** What the form around the field does for the lines in it. */
  link?: RecordLink;
  onChange?: (name: string, value: unknown) => void;
}) {
  useWidgets();
  const { node, fields, scope, values, onChange } = props;
  const name = node.attrs.name as string;
  const field = fields[name];
  const subviews = useMemo(() => subviewsOf(node), [node]);
  if (!field) return null;
  const attrs = attrsOf(node, field);
  const Widget = widgetFor(showsLines(node, field.type) ? "one2many" : attrs.widget, field.type) as ComponentType<FieldProps>;
  const readonly =
    props.readonly || !onChange || field.readonly || evalFlag(node.attrs.readonly, scope);
  const required = field.required || evalFlag(node.attrs.required, scope);
  const domain = evalAttr(node.attrs.domain, scope);
  const context = evalAttr(node.attrs.context, scope);
  return (
    <Widget
      name={name}
      value={values[name]}
      field={field}
      attrs={attrs}
      readonly={readonly}
      required={required}
      invalid={props.invalid}
      mode={props.mode}
      record={{ model: props.model, id: props.id, values, scope, link: props.link }}
      onChange={(value: unknown) => onChange?.(name, value)}
      domain={Array.isArray(domain) ? domain : []}
      context={context && typeof context === "object" && !Array.isArray(context) ? (context as Record<string, unknown>) : {}}
      models={props.models}
      subviews={subviews}
    />
  );
}
