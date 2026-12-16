// SPDX-License-Identifier: Apache-2.0
/** Places in the shell's top bar that the page below fills (ARCHITECTURE §10): the trail of
 * breadcrumbs after the app's name, and the search capsule in the middle. A view renders
 * into them with a portal; without a shell (a test, a dialog) both are `null` and the view
 * renders in place. */

import { createContext, useContext } from "react";

export interface ShellSlots {
  /** After the app's name in the top bar: the breadcrumbs of the open actions. */
  crumbs: HTMLElement | null;
  /** The middle of the top bar: the search of the open list, board or home screen. */
  search: HTMLElement | null;
}

export const ShellSlotsContext = createContext<ShellSlots>({ crumbs: null, search: null });

export function useShellSlots(): ShellSlots {
  return useContext(ShellSlotsContext);
}
