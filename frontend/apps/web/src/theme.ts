// SPDX-License-Identifier: Apache-2.0
/** The colour scheme: `data-theme` on <html> (none for `system`), remembered on this device so
 * the login page and the first paint after a reload use it too. */

import type { Theme } from "@modora/core";

const KEY = "modora.theme";

export function storedTheme(): Theme {
  try {
    const value = localStorage.getItem(KEY);
    return value === "light" || value === "dark" ? value : "system";
  } catch {
    return "system";
  }
}

export function applyTheme(theme: Theme): void {
  const root = document.documentElement;
  if (theme === "light" || theme === "dark") root.dataset.theme = theme;
  else delete root.dataset.theme;
  try {
    localStorage.setItem(KEY, theme);
  } catch {
    // private mode or storage disabled: the theme still applies to this page
  }
}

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
