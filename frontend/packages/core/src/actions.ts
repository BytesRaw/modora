// SPDX-License-Identifier: Apache-2.0
/** Menus (`sys.menu`) and window actions (`sys.action`). */

import { call } from "./rpc";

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
  type: "window" | "url" | "server";
  res_model: string | null;
  view_mode: string | null;
  domain: unknown[] | null;
  context: Record<string, unknown> | null;
  target: "current" | "new";
  url: string | null;
  method: string | null;
  help: string | null;
  /** Name of the action in addresses (`/web/<path>`), if it has one. */
  path: string | null;
  /** Set when the action opens one record (a button result, a link). */
  res_id?: number | null;
}

/** The menu tree the user may see. */
export function loadMenus(): Promise<Menu[]> {
  return call<Menu[]>("sys.menu", "load_menus");
}

/** An action by id, `action-<id>`, external id (`module.name`) or path. */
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
