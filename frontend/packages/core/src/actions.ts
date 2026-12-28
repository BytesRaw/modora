// SPDX-License-Identifier: Apache-2.0
/** Menus (`sys.menu`) and window actions (`sys.action`). */

import { call, connection } from "./rpc";
import { studioOff } from "./studio";

export interface Menu {
  id: number;
  name: string;
  icon: string | null;
  action_id: number | null;
  /** The `path` of the menu's action (its name in addresses), if it has one. */
  action_path: string | null;
  children: Menu[];
}

export interface Action {
  id: number;
  name: string;
  /** `close` (a button's answer): close the dialog the button is in. */
  type: "window" | "url" | "server" | "report" | "client" | "close";
  res_model: string | null;
  view_mode: string | null;
  /** The view of its first type, when that is not the first one of the model. */
  view_id?: number | null;
  domain: unknown[] | null;
  context: Record<string, unknown> | null;
  /** `self` (URL actions): open the address in place of the client (it reloads); `main`: open
   * in the main area and start a new breadcrumb trail; `new`: over the page, in a dialog. */
  target: "current" | "main" | "new" | "self";
  url: string | null;
  method: string | null;
  /** Client actions: the screen they open (`registry.screens`). */
  tag?: string | null;
  help: string | null;
  /** Name of the action in addresses (`/web/<path>`), if it has one. */
  path: string | null;
  /** Set when the action opens one record (a button result, a link). */
  res_id?: number | null;
  /** Report actions: the report's external id, and the records a button asked to print. */
  report?: string | null;
  res_ids?: number[];
}

/** How an action is opened: from a record (its `active_id`), on some of its records (those
 * behind a number), or on one. */
export interface ActionOptions {
  from?: { model: string; id: number };
  conditions?: unknown[];
  label?: string;
  id?: number;
}

/** Opens an action, or runs one on the record it is asked from: true when it ran there. */
export type OnAction = (action: Action | string, options?: ActionOptions) => unknown;

/** The action a button names (`type: "action"`). */
export const actionOf = (node: { attrs: Record<string, any> }): string => node.attrs.action ?? node.attrs.name;

/** How many records each of the actions `refs` lists when it is opened from a record: the
 * numbers of a form's counters. */
export function countRelated(refs: string[], activeId: number): Promise<Record<string, number>> {
  return call<Record<string, number>>("sys.action", "count_related", { args: [refs, activeId], together: true });
}

/** A report of a model, as listed in the form's Print menu. */
export interface ReportAction {
  id: number;
  name: string;
  report: string;
}

/** The reports printing `model`. */
export function loadReports(model: string): Promise<ReportAction[]> {
  return call<ReportAction[]>("sys.action", "load_reports", { args: [model], together: true });
}

/** The address of a report of records `ids` (`/report/pdf/shop.report_order/7`). */
export function reportUrl(report: string, ids: number[], format: "pdf" | "html" = "pdf", database: string | null = connection.database): string {
  const query = database ? `?db=${encodeURIComponent(database)}` : "";
  return `/report/${format}/${encodeURIComponent(report)}/${ids.join(",")}${query}`;
}

/** The menu tree the user may see. */
export function loadMenus(): Promise<Menu[]> {
  return call<Menu[]>("sys.menu", "load_menus", { together: true, ...(studioOff() ? { context: { without_customizations: true } } : {}) });
}

/** An action by id, `action-<id>`, external id (`module.name`) or path. `activeId` is the
 * record it is opened from (the form before it in the address): a domain or context written
 * as an expression uses it as `active_id`. */
export function loadAction(ref: number | string, activeId: number | null = null): Promise<Action> {
  return call<Action>("sys.action", "load_action", { args: activeId === null ? [ref] : [ref, activeId], together: true });
}

/** The view types of an action, in order (`list,form` → `["list", "form"]`). */
export function viewTypes(action: Pick<Action, "view_mode">): string[] {
  const types = (action.view_mode || "list,form")
    .split(",")
    .map((t) => t.trim())
    .filter(Boolean);
  return types.length ? types : ["list", "form"];
}
