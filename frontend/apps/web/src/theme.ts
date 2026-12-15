// SPDX-License-Identifier: Apache-2.0
/** Remembered settings of this device. The theme and the glass are in `@modora/ui`. */

export { applyGlass, applyTheme, storedGlass, storedTheme, switchTheme } from "@modora/ui";

/** Read and write a remembered on/off setting of this device. */
export function readFlag(key: string): boolean {
  try {
    return localStorage.getItem(key) === "1";
  } catch {
    return false;
  }
}

export function writeFlag(key: string, value: boolean): void {
  try {
    localStorage.setItem(key, value ? "1" : "0");
  } catch {
    // ignore: the setting lasts until the page reloads
  }
}
