// SPDX-License-Identifier: Apache-2.0
/**
 * The sheets that are open on a phone, the last one on top (ARCHITECTURE §10.2): the browser's
 * back closes the top one before it leaves the page (`openSheets.closeTop`, called by the shell
 * that owns the history), and a swipe down on its head closes it (`useSwipeDown`).
 */
import { isRtl } from "@modora/i18n";
import { type PointerEvent, type RefObject, type TouchEvent, useEffect, useRef } from "react";

const open: { close: () => void }[] = [];
const listeners = new Set<() => void>();
const changed = () => listeners.forEach((listener) => listener());

export const openSheets = {
  subscribe(listener: () => void): () => void {
    listeners.add(listener);
    return () => void listeners.delete(listener);
  },
  count: () => open.length,
  closeTop: () => open.at(-1)?.close(),
};

/** While `active`, the layer that calls this is one that back closes, with `close`. */
export function useOpenSheet(active: boolean, close: () => void): void {
  const latest = useRef(close);
  latest.current = close;
  useEffect(() => {
    if (!active) return;
    const layer = { close: () => latest.current() };
    open.push(layer);
    changed();
    return () => {
      open.splice(open.indexOf(layer), 1);
      changed();
    };
  }, [active]);
}

/** As far as a sheet is pulled before letting go closes it, or how fast (pixels per ms). */
const FAR = 90;
const FAST = 0.6;
/** How far a swipe goes sideways, and how near the edge it is not ours. */
const SIDEWAYS = 60;
const EDGE = 24;

/** Handlers for the head of a sheet (`sheet`): it follows the finger down and closes when let go
 * far enough, or springs back. A press on a button of the head stays a press. */
export function useSwipeDown(sheet: RefObject<HTMLElement | null>, close: () => void, enabled = true) {
  const from = useRef<{ y: number; at: number } | null>(null);
  if (!enabled) return {};
  const pull = (by: number) => sheet.current?.style.setProperty("translate", by > 0 ? `0 ${by}px` : "none");
  const end = (event: PointerEvent, letGo: boolean) => {
    const start = from.current;
    from.current = null;
    if (!start) return;
    const by = event.clientY - start.y;
    if (letGo && by > 10 && (by > FAR || by / Math.max(1, event.timeStamp - start.at) > FAST)) close();
    else pull(0);
  };
  return {
    onPointerDown: (event: PointerEvent<HTMLElement>) => {
      if (event.pointerType === "mouse" || (event.target as Element).closest("button, a, input")) return;
      from.current = { y: event.clientY, at: event.timeStamp };
      event.currentTarget.setPointerCapture?.(event.pointerId);
    },
    onPointerMove: (event: PointerEvent) => from.current && pull(event.clientY - from.current.y),
    onPointerUp: (event: PointerEvent) => end(event, true),
    onPointerCancel: (event: PointerEvent) => end(event, false),
  };
}

/** Handlers for a page whose sideways swipe goes to the next (1) or the one before (-1). A swipe
 * that starts at the edge of the screen is the browser's, and one on something that scrolls
 * sideways itself moves that. */
export function useSwipeSideways(go: (by: 1 | -1) => void, enabled = true) {
  const from = useRef<{ x: number; y: number } | null>(null);
  if (!enabled) return {};
  return {
    onTouchStart: (event: TouchEvent) => {
      const { clientX: x, clientY: y } = event.touches[0];
      from.current = event.touches.length === 1 && x > EDGE && x < window.innerWidth - EDGE ? { x, y } : null;
    },
    onTouchEnd: (event: TouchEvent) => {
      const start = from.current;
      from.current = null;
      const end = event.changedTouches[0];
      if (!start || !end || event.defaultPrevented) return; // something was dragged
      const [dx, dy] = [end.clientX - start.x, end.clientY - start.y];
      if (Math.abs(dx) > SIDEWAYS && Math.abs(dx) > 2 * Math.abs(dy)) go(dx < 0 !== isRtl() ? 1 : -1);
    },
    onTouchCancel: () => void (from.current = null),
  };
}
