// SPDX-License-Identifier: Apache-2.0
/**
 * What the user set on a screen, kept while they are elsewhere (ARCHITECTURE §10 *Screen
 * memory*): the search's facets, the page and sorting of a list, its open groups, the place
 * scrolled to. The shell names each action opened in the trail with an id of its own, kept in
 * the browser's history entry, so going back (the browser's button or a breadcrumb) finds the
 * screen as it was left, while opening a menu starts afresh. The memory belongs to the tab
 * (`sessionStorage`) and to the signed-in user: it survives a reload, not a log-out.
 */

import {
  createContext,
  type Dispatch,
  type SetStateAction,
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

/** The values one screen keeps, by name. They must survive JSON. */
export interface ScreenMemory {
  get<T>(name: string): T | undefined;
  set(name: string, value: unknown): void;
}

const KEY = "modora.screens";
/** Screens kept; the one unused for longest goes first. */
const MOST = 50;

type Values = Record<string, unknown>;

let owner = "";
let screens: Map<string, Values> | null = null;
let timer: ReturnType<typeof setTimeout> | undefined;

function load(): Map<string, Values> {
  if (screens) return screens;
  screens = new Map();
  try {
    const stored = JSON.parse(window.sessionStorage.getItem(KEY) ?? "null");
    if (stored?.owner === owner && Array.isArray(stored.screens)) screens = new Map(stored.screens);
  } catch {
    // no storage (private browsing) or unreadable: the memory lasts until the page unloads
  }
  return screens;
}

function save(): void {
  clearTimeout(timer);
  timer = undefined;
  if (!screens) return;
  try {
    window.sessionStorage.setItem(KEY, JSON.stringify({ owner, screens: [...screens] }));
  } catch {
    // full or forbidden: see load()
  }
}

if (typeof window !== "undefined") window.addEventListener("pagehide", () => timer !== undefined && save());

/** Whose screens these are (a user of a database): those of another user are dropped. */
export function rememberScreensOf(user: string): void {
  if (user === owner) return;
  if (timer !== undefined) save();
  owner = user;
  screens = null;
}

/** Drop every screen (the user logs out). */
export function forgetScreens(): void {
  clearTimeout(timer);
  timer = undefined;
  screens = null;
  try {
    window.sessionStorage.removeItem(KEY);
  } catch {
    // nothing was stored
  }
}

/** The memory of the screen `id`. */
export function screenMemory(id: string): ScreenMemory {
  return {
    get<T>(name: string) {
      return load().get(id)?.[name] as T | undefined;
    },
    set(name, value) {
      const all = load();
      const values = { ...all.get(id), [name]: value };
      all.delete(id); // the most recently used come last
      all.set(id, values);
      while (all.size > MOST) all.delete(all.keys().next().value as string);
      timer ??= setTimeout(save, 250);
    },
  };
}

/** The memory of the screen around a view; `null` (a dialog, a test) keeps nothing. */
export const ScreenMemoryContext = createContext<ScreenMemory | null>(null);

/** `useState` whose value the screen keeps under `name`. */
export function useKept<T>(name: string, initial: T | (() => T)): [T, Dispatch<SetStateAction<T>>] {
  const memory = useContext(ScreenMemoryContext);
  const [value, setValue] = useState<T>(() => memory?.get<T>(name) ?? (typeof initial === "function" ? (initial as () => T)() : initial));
  const first = useRef(true);
  useEffect(() => {
    if (first.current) first.current = false;
    else memory?.set(name, value);
  }, [memory, name, value]);
  return [value, setValue];
}

interface Place {
  top: number;
  left: number;
  /** What was shown there: another page or search starts where the browser puts it. */
  mark: string;
}

/** Keep the place scrolled to in the element `find` returns, and go back to it once the
 * rows are there (`ready`). */
export function useKeptScroll(name: string, ready: boolean, find: () => HTMLElement | null, mark = ""): void {
  const memory = useContext(ScreenMemoryContext);
  const restored = useRef(false);
  useLayoutEffect(() => {
    const element = memory && ready ? find() : null;
    if (!element) return;
    if (!restored.current) {
      restored.current = true;
      const place = memory?.get<Place>(name);
      if (place && place.mark === mark) {
        element.scrollTop = place.top;
        element.scrollLeft = place.left;
      }
    }
    const onScroll = () => memory?.set(name, { top: element.scrollTop, left: element.scrollLeft, mark } satisfies Place);
    element.addEventListener("scroll", onScroll, { passive: true });
    return () => element.removeEventListener("scroll", onScroll);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [memory, name, ready, mark]);
}
