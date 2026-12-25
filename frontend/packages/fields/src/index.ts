// SPDX-License-Identifier: Apache-2.0
/** The field widget registry and the built-in widgets (ARCHITECTURE §10).
 *
 * A field shows with the widget named by its `widget` attribute, else the widget named after
 * its type; an unknown widget falls back to the type's widget. */

import { type ArchNode, registry } from "@modora/core";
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
import { Many2manyTagsField, Many2oneField, X2manyListField } from "./relational";
import { ScriptField, ScriptVersionsField } from "./script";
import { StatusbarField } from "./status";
import type { FieldProps } from "./types";

export * from "./format";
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
  one2many: X2manyListField,
  many2many: Many2manyTagsField,
  many2many_tags: Many2manyTagsField,
  many2many_list: X2manyListField,
  statusbar: StatusbarField,
  badge: BadgeField,
  priority: PriorityField,
  handle: HandleField,
  script: ScriptField,
  script_versions: ScriptVersionsField,
  email: CharField,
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

/** The widget for a field node: its `widget`, else its type's, else `char`. */
export function widgetFor(widget: string | undefined, type: string) {
  return (registry.fields.get(widget) ?? registry.fields.get(type) ?? registry.fields.get("char")) as (
    props: FieldProps,
  ) => unknown;
}
