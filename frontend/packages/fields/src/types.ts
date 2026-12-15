// SPDX-License-Identifier: Apache-2.0
import type { ArchNode, FieldInfo, Fields } from "@modora/core";
import type { Scope } from "@modora/expr";

/** A row of an x2many value being edited: read values plus the client's change state. */
export interface Row {
  id: number;
  /** Stable key for new rows (their id is 0). */
  __key?: string;
  __state?: "new" | "changed" | "removed";
  [field: string]: any;
}

export interface RecordData {
  model: string;
  id: number | null;
  values: Record<string, any>;
  /** Expression scope of the record (normalized values, context, uid, today). */
  scope: Scope;
}

/** What every field widget receives (`registry.fields.add(name, Widget)`). */
export interface FieldProps {
  name: string;
  value: any;
  field: FieldInfo;
  /** The field node's attributes (`string`, `options`, `placeholder`, …). */
  attrs: Record<string, any>;
  readonly: boolean;
  required: boolean;
  /** The value was refused (a save failed on it): the widget shows it as invalid. */
  invalid?: boolean;
  mode: "form" | "list" | "kanban";
  record: RecordData;
  onChange: (value: any) => void;
  /** Evaluated `domain` and `context` attributes. */
  domain: unknown[];
  context: Record<string, unknown>;
  /** Fields of the models of the view (subviews of x2many fields included). */
  models: Record<string, Fields>;
  /** `list`/`form`/`kanban` subviews of an x2many field. */
  subviews: Partial<Record<string, ArchNode>>;
}
