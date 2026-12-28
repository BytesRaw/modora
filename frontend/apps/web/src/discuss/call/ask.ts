// SPDX-License-Identifier: Apache-2.0
/** Which call the user is asked about: the dialog with their picture, before others see it. */
import { useSyncExternalStore } from "react";

export interface Asked {
  room: { id: number; name: string };
  /** What the button says and does. */
  verb: "Call" | "Join" | "Answer";
  video: boolean;
  ring: boolean;
}

let asked: Asked | null = null;
const listeners = new Set<() => void>();

export function askFirst(next: Asked | null): void {
  asked = next;
  listeners.forEach((listener) => listener());
}

export const useAsked = (): Asked | null =>
  useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => void listeners.delete(listener);
    },
    () => asked,
  );
