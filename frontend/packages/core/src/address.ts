// SPDX-License-Identifier: Apache-2.0
/**
 * Web client addresses (ARCHITECTURE §10): `/web/<action>[/<id>|/new]…`, the actions opened
 * in turn, each named by its `path` (or `action-<id>`) and followed by the record open in its
 * form, if any. `/web/contacts/42/contact-tags` is the tags opened from contact 42, so the
 * breadcrumbs survive a reload. The view type of the last action, when not its first one, is
 * the `view` query parameter.
 */

import type { Action, Menu } from "./actions";

/** One action of an address and the record open in its form (`"new"`: a new record). */
export interface Step {
  ref: string;
  id: number | "new" | null;
}

/** The steps of an address below `/web/` (`"contacts/42/contact-tags"`). A record segment
 * that follows no action, or another record, ends the address. */
export function parseSteps(path: string): Step[] {
  const steps: Step[] = [];
  for (const segment of path.split("/").filter(Boolean)) {
    const last = steps[steps.length - 1];
    if (segment === "new" || /^[0-9]+$/.test(segment)) {
      if (!last || last.id !== null) break;
      last.id = segment === "new" ? "new" : Number(segment);
    } else {
      steps.push({ ref: segment, id: null });
    }
  }
  return steps;
}

/** The address below `/web/` of `steps` (the inverse of {@link parseSteps}). */
export function formatSteps(steps: Step[]): string {
  return steps.map((step) => (step.id === null ? step.ref : `${step.ref}/${step.id}`)).join("/");
}

/** The name of an action in addresses: its `path`, or `action-<id>`. */
export function actionRef(action: Pick<Action, "id" | "path">): string {
  return action.path || `action-${action.id}`;
}

/** The first menu of a tree (depth first) that opens an action. */
export function firstActionMenu(menu: Menu): Menu | null {
  if (menu.action_id) return menu;
  for (const child of menu.children) {
    const found = firstActionMenu(child);
    if (found) return found;
  }
  return null;
}

/** The name in addresses of the action a menu opens. */
export function menuRef(menu: Menu): string | null {
  return menu.action_id ? menu.action_path || `action-${menu.action_id}` : null;
}

/** The path from a root menu to the first menu opening the action named `ref` (or with id
 * `actionId`), or `[]`. */
export function findMenuPath(menus: Menu[], ref: string, actionId?: number): Menu[] {
  for (const menu of menus) {
    if (menu.action_id && (menuRef(menu) === ref || menu.action_id === actionId)) return [menu];
    const path = findMenuPath(menu.children, ref, actionId);
    if (path.length) return [menu, ...path];
  }
  return [];
}
