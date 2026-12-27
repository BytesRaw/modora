// SPDX-License-Identifier: Apache-2.0
/** What the user wrote and has not saved or sent yet: a page that holds some is not reloaded
 * under them (a new release waits, ARCHITECTURE §10.3). */

import { useEffect } from "react";

let count = 0;
const listeners = new Set<() => void>();

export const unsaved = {
  subscribe(listener: () => void): () => void {
    listeners.add(listener);
    return () => void listeners.delete(listener);
  },
  /** How many forms and texts on the page are not saved. */
  count: () => count,
};

/** While `active`, the page holds something that a reload would lose. */
export function useUnsaved(active: boolean): void {
  useEffect(() => {
    if (!active) return;
    count += 1;
    listeners.forEach((listener) => listener());
    return () => {
      count -= 1;
      listeners.forEach((listener) => listener());
    };
  }, [active]);
}
