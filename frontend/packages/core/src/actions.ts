// SPDX-License-Identifier: Apache-2.0
/** Menus (`sys.menu`) and window actions (`sys.action`). */

import { call } from "./rpc";

export interface Menu {
  id: number;
  name: string;
  icon: string | null;
  action_id: number | null;
  children: Menu[];
}

export interface Action {
  id: number;
  name: string;
  type: "window" | "url" | "server";
  res_model: string | null;
  view_mode: string | null;
  domain: unknown[] | null;
  context: Record<string, unknown> | null;
  target: "current" | "new";
  url: string | null;
  method: string | null;
  help: string | null;
  /** Set when the action opens one record (a button result, a link). */
  res_id?: number | null;
}

/** The menu tree the user may see. */
export function loadMenus(): Promise<Menu[]> {
  return call<Menu[]>("sys.menu", "load_menus");
}

/** A window action by id or external id. */
export function loadAction(ref: number | string): Promise<Action> {
  return call<Action>("sys.action", "load_action", { args: [ref] });
}

/** The view types of an action, in order (`list,form` → `["list", "form"]`). */
export function viewTypes(action: Pick<Action, "view_mode">): string[] {
  const types = (action.view_mode || "list,form")
    .split(",")
    .map((t) => t.trim())
    .filter(Boolean);
  return types.length ? types : ["list", "form"];
}
