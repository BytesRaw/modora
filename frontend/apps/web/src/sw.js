// SPDX-License-Identifier: Apache-2.0
/**
 * The service worker of the client (ARCHITECTURE §10.3), served at `/web/sw.js`: it keeps the
 * files of the program on the device, so Modora opens at once and without a connection, and shows
 * push notifications. It keeps files of the program only: what the server says about records
 * (`/rpc`, `/web/session`, `/web/content` …) passes by and is never stored.
 *
 * The build (vite.config.ts) puts in the version and the files, the server the reserved paths.
 * Another release is another version, so the browser installs it beside the one in use; it takes
 * over once a page says so (`src/pwa.ts`).
 */
const VERSION = "__VERSION__";
const FILES = __FILES__;
const RESERVED = __RESERVED__;

const PREFIX = "modora-program-";
const PROGRAM = PREFIX + VERSION;
const DIST = "/web/static/web/dist/";
const PAGE = `${DIST}index.html`;
/** A file with a hash in its name never changes. */
const lasting = (path) => path.startsWith(`${DIST}assets/`);

self.addEventListener("install", (event) => {
  event.waitUntil(
    (async () => {
      const program = await caches.open(PROGRAM);
      await Promise.all(
        FILES.map(async (path) => {
          const had = lasting(path) ? await caches.match(path) : undefined;
          const file = had ?? (await fetch(path, { cache: lasting(path) ? "default" : "no-cache" }));
          if (!file.ok) throw new Error(`${path}: ${file.status}`);
          await program.put(path, file);
        }),
      );
    })(),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      // pages still open run the release before this one, and may load more of it
      const older = (await caches.keys()).filter((name) => name.startsWith(PREFIX) && name !== PROGRAM);
      await Promise.all(older.slice(0, -1).map((name) => caches.delete(name)));
      await self.clients.claim();
    })(),
  );
});

/** Whether an address is a page of the client. */
function isPage(path) {
  return path === "/web" || (path.startsWith("/web/") && !RESERVED.includes(path.split("/")[2]));
}

async function page(request) {
  const program = await caches.open(PROGRAM);
  return (await program.match(PAGE)) ?? fetch(request);
}

/** A file of this release: from here, so that no page mixes two of them. One with a hash:
 * whichever release it is of, else kept once it is loaded. */
async function kept(request) {
  const program = await caches.open(PROGRAM);
  const had = (await program.match(request)) ?? (lasting(new URL(request.url).pathname) ? await caches.match(request) : undefined);
  if (had) return had;
  const file = await fetch(request);
  if (file.ok) await program.put(request, file.clone());
  return file;
}

/** A file that may change (the modules of other addons): the server's, or without a connection
 * the last one. */
async function fresh(request) {
  const program = await caches.open(PROGRAM);
  try {
    const file = await fetch(request);
    if (file.ok) await program.put(request, file.clone());
    return file;
  } catch (error) {
    const had = await program.match(request);
    if (had) return had;
    throw error;
  }
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  const { origin, pathname } = new URL(request.url);
  if (request.method !== "GET" || origin !== self.location.origin) return;
  if (request.mode === "navigate") {
    if (isPage(pathname)) event.respondWith(page(request));
  } else if (lasting(pathname) || FILES.includes(pathname)) {
    event.respondWith(kept(request));
  } else if (pathname.startsWith("/web/static/")) {
    event.respondWith(fresh(request));
  }
});

self.addEventListener("message", (event) => {
  if (event.data?.type === "activate") void self.skipWaiting();
});

// ------------------------------------------------------------------ push notifications
/** Where a notification leads: a page of the client, nothing else. */
const pageOf = (url) => (typeof url === "string" && /^\/web(\/|\?|$)/.test(url) ? url : "/web");

self.addEventListener("push", (event) => {
  let said = {};
  try {
    said = event.data?.json() ?? {};
  } catch {
    // not ours: the user still hears that there is something
  }
  const { title = "Modora", body = "There is something new for you.", url, tag, unread, ring, over } = said;
  event.waitUntil(
    (async () => {
      if (typeof unread === "number") navigator.setAppBadge?.(unread).catch(() => undefined);
      // a page in front of the user rings itself; browsers other than these want to be shown something
      if (ring && /Chrome|Firefox/.test(navigator.userAgent)) {
        const pages = await self.clients.matchAll({ type: "window" });
        if (pages.some((one) => one.focused)) return;
      }
      await self.registration.showNotification(title, {
        body,
        tag,
        renotify: Boolean(tag) && !over,
        silent: over ? true : undefined,
        // somebody waits for an answer: it stays until there is one
        requireInteraction: Boolean(ring),
        vibrate: ring ? [400, 200, 400, 200, 400, 1000, 400, 200, 400, 200, 400] : undefined,
        icon: `${DIST}icon-192.png`,
        badge: `${DIST}badge-96.png`,
        data: { url: pageOf(url) },
      });
      if (!over) return;
      // it took the place of the ringing, and has nothing to say itself
      await new Promise((done) => setTimeout(done, 1_500));
      for (const shown of await self.registration.getNotifications({ tag })) shown.close();
    })(),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = pageOf(event.notification.data?.url);
  event.waitUntil(
    (async () => {
      const pages = await self.clients.matchAll({ type: "window" });
      const open = pages.find((one) => one.focused) ?? pages[0];
      if (!open) return self.clients.openWindow(url);
      await open.focus();
      open.postMessage({ type: "open", url });
    })(),
  );
});
