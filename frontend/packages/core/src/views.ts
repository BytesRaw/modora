// SPDX-License-Identifier: Apache-2.0
/** View descriptions from `get_views` (ARCHITECTURE §6). */

import { locale, plural, t } from "@modora/i18n";
import type { Action } from "./actions";
import { call } from "./rpc";
import { studioOff } from "./studio";

export interface ArchNode {
  tag: string;
  attrs: Record<string, any>;
  children: ArchNode[];
}

export interface FieldInfo {
  type: string;
  string: string;
  help: string | null;
  required: boolean;
  readonly: boolean;
  store: boolean;
  /** Usable in a domain: stored, or computed with a search method. */
  searchable?: boolean;
  sortable: boolean;
  groupable: boolean;
  /** Made in the client (`sys.custom_field`). */
  custom?: boolean;
  /** Changing it in a form may change other fields (the form calls `onchange`). */
  on_change?: boolean;
  relation?: string;
  relation_field?: string;
  selection?: [string, string][];
  digits?: [number, number];
  size?: number;
  related?: string;
  /** The widget it shows with unless the view names one. */
  widget?: string;
  /** What computes it, for a field made without code. */
  formula?: string;
  /** A text kept per language (`translate=True`). */
  translate?: boolean;
}

export type Fields = Record<string, FieldInfo>;

/** What the user may do with a model's records; `"some"`: a record rule decides for each
 * record (`record_access` tells). The server checks every call; this is what to offer. */
export interface Access {
  create: boolean;
  write: boolean | "some";
  unlink: boolean | "some";
}

export const FULL_ACCESS: Access = { create: true, write: true, unlink: true };

/** A method lists offer for the selected records (`@api.batch_action`). */
export interface BatchAction {
  name: string;
  string: string;
  icon: string | null;
  confirm: string | null;
}

/** An action on records made in Settings (a `sys.action` of the type `server`). */
export interface RecordAction {
  id: number;
  name: string;
  /** The question asked before it runs. */
  confirm: string | null;
  in_list: boolean;
  in_form: boolean;
  /** Only for some records: `sys.action.matching_actions` tells for one. */
  conditional: boolean;
}

/** What running an action on records came to. */
export interface ActionRun {
  state: "done" | "partial" | "failed";
  count: number;
  /** Records it was not for. */
  skipped: number;
  error: string | null;
  /** An action to open. */
  action: Action | null;
}

export function runRecordAction(action: number, ids: number[], context: Record<string, unknown> = {}): Promise<ActionRun> {
  return call<ActionRun>("sys.action", "run", { ids: [action], args: [ids], context });
}

/** What to tell the user after a run. */
export function runMessage(name: string, run: ActionRun): string {
  if (run.state === "failed") return run.error ?? t("{name} failed.", { name });
  const count = plural(run.count, "1 record", "{count} records");
  const skipped = run.skipped ? t(", {skipped} left out", { skipped: run.skipped.toLocaleString(locale()) }) : "";
  return `${name}: ${count}${skipped}${run.error ? `. ${run.error}` : ""}`;
}

export interface ViewDescription {
  /** Views of the records of x2many fields, by the keys that the fields' `views` hold. */
  subviews?: Record<string, { id: number | null; model: string; arch: ArchNode }>;
  views: Record<string, { id: number | null; model: string; arch: ArchNode }>;
  /** `rec_name`: the field a name typed for a new record goes to, if the model has one. */
  models: Record<string, { fields: Fields; access?: Access; rec_name?: string | null; batch_actions?: BatchAction[]; record_actions?: RecordAction[] }>;
}

/** Puts the views that fields name by key (`views: {form: "shop.line_form"}`) among the
 * fields' children, beside those written in place. A view is one object however often it is
 * used, so a model whose lines are of the same model makes a circle: walk views field by
 * field (never through a field's children), and keep them out of structural sharing. */
export function linkSubviews(description: ViewDescription): ViewDescription {
  const { views, subviews = {} } = description;
  const link = (node: ArchNode) => {
    const keys = node.tag === "field" ? (node.attrs.views as Record<string, string> | undefined) : undefined;
    for (const child of node.children) link(child);
    for (const [type, key] of Object.entries(keys ?? {})) {
      // a view of the model itself that was asked for is not repeated in `subviews`
      const own = Object.values(views).find((view) => key === `${view.model}/${type}` && view.arch.tag === type);
      const found = subviews[key] ?? own;
      if (found) node.children.push(found.arch);
    }
  };
  // the trees are collected first: linking makes them reach each other
  for (const { arch } of [...Object.values(views), ...Object.values(subviews)]) link(arch);
  return description;
}

/** The queries of view descriptions that show records of `model`: its own screens, and those of
 * other models with its records as lines. */
export const viewsShowing = (model: string) => ({
  queryKey: ["views"],
  predicate: ({ queryKey, state }: { queryKey: readonly unknown[]; state: { data: unknown } }) =>
    queryKey[1] === model || model in ((state.data as ViewDescription | undefined)?.models ?? {}),
});

/** `ids`: the views to load where it is not the first of the type. */
export async function loadViews(model: string, types: string[], ids: Record<string, number> = {}): Promise<ViewDescription> {
  const description = await call<ViewDescription>(model, "get_views", {
    args: [types.map((type) => [ids[type] ?? null, type])],
    together: true,
    ...(studioOff() ? { context: { without_customizations: true } } : {}),
  });
  return linkSubviews(description);
}
