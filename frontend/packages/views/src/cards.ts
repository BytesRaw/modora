// SPDX-License-Identifier: Apache-2.0
/** The rows of a list as cards on a phone (ARCHITECTURE §10.2): what a card shows of its record,
 * and choosing one by holding it. */

import type { ArchNode, Fields } from "@modora/core";
import { type MouseEvent, type PointerEvent, useEffect, useRef } from "react";

type Values = Record<string, unknown>;

/** Beside the title: a state, below it up to this many columns that have a value. */
const LINES = 4;
const STATE_NAMES = new Set(["state", "status", "stage_id"]);

export type CardPart = "title" | "state" | "line";

function hasValue(value: unknown): boolean {
  return !(value === false || value === null || value === undefined || value === "" || (Array.isArray(value) && value.length === 0));
}

/** The place of each column in the card of `record`; the ones left out have none. */
export function cardParts(record: Values, columns: ArchNode[], fields: Fields): Map<string, CardPart> {
  const parts = new Map<string, CardPart>();
  const shown = columns.filter((node) => node.attrs.widget !== "handle" && fields[node.attrs.name]?.type !== "binary");
  const [title, ...rest] = shown;
  if (!title) return parts;
  parts.set(title.attrs.name, "title");
  const state = rest.find((node) => {
    const name = node.attrs.name as string;
    return (node.attrs.widget === "badge" || node.attrs.widget === "statusbar" || STATE_NAMES.has(name)) && fields[name]?.type !== "boolean" && hasValue(record[name]);
  });
  if (state) parts.set(state.attrs.name, "state");
  for (const node of rest.filter((one) => one !== state && hasValue(record[one.attrs.name])).slice(0, LINES)) parts.set(node.attrs.name, "line");
  return parts;
}

/** How long a card is held, and how far the finger may wander meanwhile. */
const HOLD = 450;
const WANDER = 10;

/** Holding a card with a finger calls `onHold` with its record; the click that comes when the
 * finger is let go is not one (`held` says so, once). */
export function useHold(enabled: boolean, onHold: (id: number) => void) {
  const press = useRef<{ timer: number; x: number; y: number } | null>(null);
  const done = useRef(false);
  const stop = () => {
    window.clearTimeout(press.current?.timer);
    press.current = null;
  };
  useEffect(() => stop, []);
  return {
    held: () => {
      const was = done.current;
      done.current = false;
      return was;
    },
    handlers: (id: number) =>
      enabled
        ? {
            onPointerDown: (event: PointerEvent) => {
              stop();
              done.current = false;
              if (event.pointerType === "mouse") return;
              const timer = window.setTimeout(() => {
                press.current = null;
                done.current = true;
                navigator.vibrate?.(12);
                onHold(id);
              }, HOLD);
              press.current = { timer, x: event.clientX, y: event.clientY };
            },
            onPointerMove: (event: PointerEvent) => {
              if (press.current && Math.hypot(event.clientX - press.current.x, event.clientY - press.current.y) > WANDER) stop();
            },
            onPointerUp: stop,
            onPointerCancel: stop, // the list scrolls
            onContextMenu: (event: MouseEvent) => {
              // the browser's own menu for a held finger; a mouse keeps its right button
              if ((event.nativeEvent as unknown as { pointerType?: string }).pointerType === "touch" || press.current || done.current) event.preventDefault();
            },
          }
        : {},
  };
}
