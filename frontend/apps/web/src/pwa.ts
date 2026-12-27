// SPDX-License-Identifier: Apache-2.0
/**
 * The client as an installed app (ARCHITECTURE §10.3): registers the service worker
 * (`src/sw.js`), says whether the device is offline and whether another release is ready, and
 * moves to that release without losing what is being written: by itself while nobody looks at
 * the page, else when the user says so.
 */
import { bus, unsaved } from "@modora/core";
import { useSyncExternalStore } from "react";

/** An open page asks for another release this often, and whenever it is looked at again. */
const ASK_EVERY = 30 * 60_000;
const ASK_AGAIN = 60_000;

function store<T>(value: T) {
  const listeners = new Set<() => void>();
  return {
    get: () => value,
    set(next: T) {
      if (next === value) return;
      value = next;
      for (const listener of listeners) listener();
    },
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => void listeners.delete(listener);
    },
  };
}

// ------------------------------------------------------------------ the connection
const online = store(typeof navigator === "undefined" || navigator.onLine !== false);
if (typeof window !== "undefined") {
  window.addEventListener("online", () => online.set(true));
  window.addEventListener("offline", () => online.set(false));
}
export const useOnline = () => useSyncExternalStore(online.subscribe, online.get);

// ------------------------------------------------------------------ another release
const ready = store(false);
export const useReleaseReady = () => useSyncExternalStore(ready.subscribe, ready.get);

let registration: ServiceWorkerRegistration | undefined;
let registering: Promise<ServiceWorkerRegistration | undefined> = Promise.resolve(undefined);
/** The service worker of the app, once it runs (`undefined` where there is none). */
export const appWorker = async () => ((await registering) ? navigator.serviceWorker.ready : undefined);
let moving = false;

/** Whether a reload would lose nothing: no form or text unsaved, no dialog open, no field in
 * use, nothing typed that waits to be sent. */
export function mayReload(page: Document = document): boolean {
  if (unsaved.count() || page.querySelector("[role=dialog], [role=alertdialog]")) return false;
  return !page.activeElement?.matches("input, textarea, select, [contenteditable=''], [contenteditable='true']");
}

/** Go on to the release that is ready. */
export function moveToRelease(): void {
  moving = true;
  const waiting = registration?.waiting;
  // the worker takes over first (`controllerchange`), so the page loads its files
  if (waiting) waiting.postMessage({ type: "activate" });
  else window.location.reload();
}

const moveUnseen = () => {
  if (ready.get() && document.hidden && mayReload()) moveToRelease();
};

/** Register the worker and follow its releases; `open` shows the page a notification is about. */
export function startApp(open: (url: string) => void): void {
  const worker = typeof navigator === "undefined" ? undefined : navigator.serviceWorker;
  if (!worker || import.meta.env.DEV) return; // plain http, or a development server
  let controlled = Boolean(worker.controller);
  worker.addEventListener("controllerchange", () => {
    if (moving) window.location.reload();
    else if (controlled) ready.set(true); // another page moved on: this one still runs the old one
    controlled = true;
  });
  worker.addEventListener("message", (event) => {
    if (event.data?.type === "open" && typeof event.data.url === "string") open(event.data.url);
  });
  let asked = Date.now();
  const ask = () => {
    if (!registration || Date.now() - asked < ASK_AGAIN) return;
    asked = Date.now();
    registration.update().catch(() => undefined); // offline: later
  };
  registering = worker
    .register("/web/sw.js", { scope: "/web", updateViaCache: "none" })
    .then((found) => {
      registration = found;
      const follow = () => {
        if (found.waiting && worker.controller) ready.set(true);
        found.installing?.addEventListener("statechange", follow);
        moveUnseen();
      };
      found.addEventListener("updatefound", follow);
      follow();
      return found;
    })
    .catch((error) => void console.warn("the service worker was not registered", error));
  setInterval(ask, ASK_EVERY);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) moveUnseen();
    else ask();
  });
  // the server was away: often because it was updated
  bus.onReturn(() => {
    asked = 0;
    ask();
  });
}

// ------------------------------------------------------------------ installing
interface InstallPrompt extends Event {
  prompt: () => Promise<unknown>;
}
const prompt = store<InstallPrompt | null>(null);
if (typeof window !== "undefined") {
  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    prompt.set(event as InstallPrompt);
  });
  window.addEventListener("appinstalled", () => prompt.set(null));
}

/** Whether the page runs as an installed app. */
export function isInstalled(): boolean {
  if (typeof window === "undefined") return false;
  return Boolean(window.matchMedia?.("(display-mode: standalone)").matches || (navigator as { standalone?: boolean }).standalone);
}

/** An iPhone or iPad (which says it is a Mac, with a touch screen). */
export function isApple(): boolean {
  return /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
}

/** Safari on a Mac, from the version (17) that installs web apps. */
export function isMacSafari(agent = navigator.userAgent): boolean {
  return /Macintosh/.test(agent) && !/Chrome|Chromium|Edg|Firefox/.test(agent) && Number(/Version\/(\d+).* Safari/.exec(agent)?.[1] ?? 0) >= 17;
}

/** How this browser installs the app: a call that asks the user (Chrome, Edge and others on
 * Android, Windows, macOS and Linux), where they do it themselves the steps to show (`"ios"`,
 * `"mac"`), or `null` (installed, or not possible). */
export type Install = (() => void) | "ios" | "mac" | null;

export function useInstall(): Install {
  const event = useSyncExternalStore(prompt.subscribe, prompt.get);
  if (isInstalled()) return null;
  if (event) {
    return () => {
      prompt.set(null); // it works once
      void event.prompt();
    };
  }
  return isApple() ? "ios" : isMacSafari() ? "mac" : null;
}
