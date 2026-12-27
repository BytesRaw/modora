// SPDX-License-Identifier: Apache-2.0
/** What the client leaves on the device about its user, and taking it away when they sign out. */

/** How this device looks: it says nothing about anybody. */
const LOOKS = new Set(["modora.theme", "modora.glass", "modora.sidebar.collapsed", "modora.calendar"]);
const cleanups = new Set<() => Promise<unknown> | unknown>();

/** Run `cleanup` before the user signs out, while their session still lasts. */
export function onSignOut(cleanup: () => Promise<unknown> | unknown): () => void {
  cleanups.add(cleanup);
  return () => void cleanups.delete(cleanup);
}

/** What was registered with `onSignOut`. Something that fails holds nobody back. */
export async function runSignOut(): Promise<void> {
  await Promise.all([...cleanups].map(async (cleanup) => cleanup()).map((done) => done.catch(() => undefined)));
}

/** Drop everything kept in the browser about the user: drafts, records opened, screens,
 * notifications shown. The files of the program and the looks of the device stay. */
export async function forgetUser(): Promise<void> {
  for (const store of ["localStorage", "sessionStorage"] as const) {
    try {
      const storage = window[store];
      for (const key of Object.keys(storage)) if (key.startsWith("modora.") && !LOOKS.has(key)) storage.removeItem(key);
    } catch {
      // no storage: nothing was kept
    }
  }
  try {
    await (navigator as { clearAppBadge?: () => Promise<void> }).clearAppBadge?.();
    const worker = await navigator.serviceWorker?.getRegistration("/web");
    for (const shown of (await worker?.getNotifications()) ?? []) shown.close();
  } catch {
    // not supported here
  }
}
