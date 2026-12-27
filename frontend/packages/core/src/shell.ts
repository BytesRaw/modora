// SPDX-License-Identifier: Apache-2.0
/** Places in the shell's bars that the page below fills (ARCHITECTURE §10): the trail of
 * breadcrumbs after the app's name, the search capsule in the middle and, on phones, the
 * actions in the bar at the bottom. A view renders into them with a portal; without a shell
 * (a test, a dialog) they are `null` and the view renders in place. */

import { createContext, useContext } from "react";

export interface ShellSlots {
  /** After the app's name in the top bar: the breadcrumbs of the open actions. */
  crumbs: HTMLElement | null;
  /** The middle of the top bar: the search of the open list, board or home screen. */
  search: HTMLElement | null;
  /** Phones: the bar at the bottom, where the page's actions take the place of the menus. */
  actions?: HTMLElement | null;
}

export const ShellSlotsContext = createContext<ShellSlots>({ crumbs: null, search: null, actions: null });

export function useShellSlots(): ShellSlots {
  return useContext(ShellSlotsContext);
}
