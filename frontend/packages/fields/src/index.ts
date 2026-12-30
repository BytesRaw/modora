// SPDX-License-Identifier: Apache-2.0
/** The field widget registry and the built-in widgets (ARCHITECTURE §10).
 *
 * A field shows with the widget named by its `widget` attribute, else the widget named after
 * its type; an unknown widget falls back to the type's widget. */

import { type ArchNode, type FieldInfo, registry } from "@modora/core";
import {
  BadgeField,
  BooleanField,
  CharField,
  DateField,
  DatetimeField,
  HandleField,
  HtmlField,
  JsonField,
  NumberField,
  PriorityField,
  SelectionField,
  FloatTimeField,
  TextField,
} from "./basic";
import { BinaryField, ImageField } from "./binary";
import { FormulaField, FormulaGuideField, ModelFieldField } from "./formula";
import { Many2manyTagsField, Many2oneField } from "./relational";
import { ScriptField, ScriptVersionsField } from "./script";
import { StatusbarField } from "./status";
import type { FieldProps } from "./types";

export * from "./format";
export { FormulaInput, type FormulaOptions, useModelFields } from "./formula";
export { Many2oneField, normalize } from "./relational";
export * from "./services";
export type * from "./types";

const builtins: Record<string, (props: FieldProps) => unknown> = {
  char: CharField,
  text: TextField,
  html: HtmlField,
  integer: NumberField,
  float: NumberField,
  monetary: NumberField,
  float_time: FloatTimeField,
  boolean: BooleanField,
  date: DateField,
  datetime: DatetimeField,
  selection: SelectionField,
  json: JsonField,
  binary: BinaryField,
  image: ImageField,
  many2one: Many2oneField,
  many2one_avatar: Many2oneField,
  many2many: Many2manyTagsField,
  many2many_tags: Many2manyTagsField,
  statusbar: StatusbarField,
  badge: BadgeField,
  priority: PriorityField,
  handle: HandleField,
  script: ScriptField,
  formula: FormulaField,
  formula_guide: FormulaGuideField,
  model_field: ModelFieldField,
  script_versions: ScriptVersionsField,
  email: CharField,
  phone: CharField,
  url: CharField,
};

for (const [name, widget] of Object.entries(builtins)) registry.fields.add(name, widget);

/** Whether a field node shows its records as lines, with views of their own (as the server's
 * `shows_lines` says it), not as tags or by a widget of an addon. */
export function showsLines(node: ArchNode, type: string): boolean {
  const widget = node.attrs.widget as string | undefined;
  if (type !== "one2many" && type !== "many2many") return false;
  if (!widget) return type === "one2many" || node.children.length > 0 || Boolean(node.attrs.mode);
  return widget === "one2many" || widget === "many2many_list";
}

/** The attributes of a field node; one that names no widget has the field's own (an email
 * address made without code). */
export function attrsOf(node: ArchNode, field: FieldInfo): ArchNode["attrs"] {
  return field.widget && !node.attrs.widget ? { ...node.attrs, widget: field.widget } : node.attrs;
}

/** The widget for a field node: its `widget`, else its type's, else `char`. */
export function widgetFor(widget: string | undefined, type: string) {
  return (registry.fields.get(widget) ?? registry.fields.get(type) ?? registry.fields.get("char")) as (
    props: FieldProps,
  ) => unknown;
}
