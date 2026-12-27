// SPDX-License-Identifier: Apache-2.0
import { useSyncExternalStore } from "react";

/** Whether a media query matches, kept up to date. */
export function useMedia(query: string): boolean {
  return useSyncExternalStore(
    (notify) => {
      const list = window.matchMedia?.(query);
      list?.addEventListener?.("change", notify);
      return () => list?.removeEventListener?.("change", notify);
    },
    () => Boolean(window.matchMedia?.(query).matches),
    () => false,
  );
}

/** Up to this width the layout is a phone's (ARCHITECTURE §10.2); the stylesheets say the same. */
export const PHONE = "(max-width: 600px)";

export function usePhone(): boolean {
  return useMedia(PHONE);
}
