// SPDX-License-Identifier: Apache-2.0
/** Screens without the changes made in the studio (ARCHITECTURE §6.6): `?studio=off` in the
 * address, for this tab until `?studio=on` or *Show them*. */

const KEY = "modora.studio";

/** Read the address once, when the client starts; the choice holds for the tab. */
export function readStudioChoice(search: string = window.location.search): void {
  const choice = new URLSearchParams(search).get("studio");
  try {
    if (choice === "off") sessionStorage.setItem(KEY, "off");
    else if (choice === "on") sessionStorage.removeItem(KEY);
  } catch {
    // no storage: the address alone cannot keep the choice
  }
}

/** Whether this tab shows every screen as the modules define it. */
export function studioOff(): boolean {
  try {
    return typeof sessionStorage !== "undefined" && sessionStorage.getItem(KEY) === "off";
  } catch {
    return false;
  }
}
