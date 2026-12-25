// SPDX-License-Identifier: Apache-2.0
import type { Action, ArchNode, FieldInfo, Fields } from "@modora/core";
import type { Scope } from "@modora/expr";

/** A row of an x2many value being edited: read values plus the client's change state. */
export interface Row {
  id: number;
  /** Stable key for new rows (their id is 0). */
  __key?: string;
  __state?: "new" | "changed" | "removed";
  /** The fields edited since the row was read: only these are saved (without it, all are). */
  __changes?: string[];
  /** Only what changed of the row is here: the rest of it was not read. */
  __partial?: boolean;
  /** The row has the values its form shows, not only those of the list. */
  __form?: boolean;
  [field: string]: any;
}

/** The record a line is edited in, as `onchange` takes it: `field` is the line's Many2one to
 * it, `values` its changes that are not saved yet. */
export interface LineParent {
  field: string;
  id: number | null;
  values: Record<string, unknown>;
  parent?: LineParent;
}

/** What a form lets the widgets of its lines do. */
export interface RecordLink {
  /** The form's record is a line itself, of this one. */
  parent?: LineParent;
  /** Something that changes the record is on its way: a save waits for it. */
  pending: (work: Promise<unknown>) => void;
  /** Read the saved record again (what the user edited stays). */
  reload: () => Promise<void>;
  /** How many times the record was read: what was read beside it before is out of date. */
  reads: number;
  /** Open what a button of a line answers. */
  onAction?: (action: Action | string) => unknown;
}

export interface RecordData {
  model: string;
  id: number | null;
  values: Record<string, any>;
  /** Expression scope of the record (normalized values, context, uid, today). */
  scope: Scope;
  /** The form that shows the record, if one does. */
  link?: RecordLink;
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
