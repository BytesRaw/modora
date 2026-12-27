// SPDX-License-Identifier: Apache-2.0
/** P21.5 and P21.6: the installed app: it opens without a connection, moves to a new release
 * without losing what is being written, leaves nothing behind after signing out, and is told of
 * news while it is closed. */

import { createServer, request } from "node:http";
import type { AddressInfo } from "node:net";
import { type BrowserContext, expect, type Page, test } from "@playwright/test";
import { rpc } from "./rpc";

// the whole browser: the small one for tests has no notifications
test.use({ channel: "chromium", serviceWorkers: "allow", viewport: { width: 390, height: 844 } });

async function login(page: Page) {
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
}

/** Wait until the page is served by the installed program. */
async function installed(page: Page) {
  await page.evaluate(async () => {
    await navigator.serviceWorker.ready;
    if (!navigator.serviceWorker.controller) await new Promise((done) => navigator.serviceWorker.addEventListener("controllerchange", done, { once: true }));
  });
}

/** Everything the caches hold. */
const cached = (page: Page) =>
  page.evaluate(async () => {
    const paths: string[] = [];
    for (const name of await caches.keys()) for (const request of await (await caches.open(name)).keys()) paths.push(new URL(request.url).pathname);
    return paths;
  });

test("it can be installed", async ({ page }) => {
  await login(page);
  await installed(page);
  const address = await page.locator("link[rel=manifest]").getAttribute("href");
  const manifest = await (await page.request.get(address as string)).json();
  expect(manifest).toMatchObject({ start_url: "/web", scope: "/web", display: "standalone" });
  for (const icon of manifest.icons) {
    const size = await page.evaluate(async (src) => {
      const image = new Image();
      image.src = src;
      await image.decode();
      return `${image.naturalWidth}x${image.naturalHeight}`;
    }, new URL(icon.src, new URL(address as string, page.url())).href);
    expect(size).toBe(icon.sizes);
  }
  const browser = await page.context().newCDPSession(page);
  const { installabilityErrors } = await browser.send("Page.getInstallabilityErrors");
  // a private window, as tests use, cannot install anything: the only thing it may complain of
  expect(installabilityErrors.map((error) => error.errorId).filter((id) => id !== "in-incognito")).toEqual([]);
});

test("it opens without a connection, says so, and keeps no record", async ({ page, context }) => {
  await login(page);
  await installed(page);
  await rpc(page.request, "contact.contact", "create", [{ name: "0 Kept On The Server" }]);
  await page.goto(`/web/contacts?view=list`);
  await expect(page.getByText("Kept On The Server").first()).toBeVisible();

  await context.setOffline(true);
  await expect(page.getByText("You are offline.")).toBeVisible();
  await page.reload();
  await expect(page.getByRole("heading", { name: "You are offline" })).toBeVisible();
  await expect(page.getByText("Kept On The Server")).toHaveCount(0);
  const paths = await cached(page);
  expect(paths.length).toBeGreaterThan(5);
  expect(paths.filter((path) => !path.startsWith("/web/static/"))).toEqual([]);

  await context.setOffline(false);
  await expect(page.getByText("Kept On The Server").first()).toBeVisible();
});

/** The server behind an address of its own, which serves another release once it is told to (the
 * browser asks for a service worker past the routes of a test). */
async function server(target: string) {
  let version = "";
  const proxy = createServer((incoming, outgoing) => {
    const { hostname, port } = new URL(target);
    const headers = { ...incoming.headers, "accept-encoding": "identity" };
    const asked = request({ hostname, port, path: incoming.url, method: incoming.method, headers }, (answer) => {
      if (incoming.url !== "/web/sw.js" || !version) {
        outgoing.writeHead(answer.statusCode ?? 500, answer.headers);
        return void answer.pipe(outgoing);
      }
      const { "content-length": _length, ...kept } = answer.headers;
      let body = "";
      answer.setEncoding("utf-8").on("data", (part) => (body += part));
      answer.on("end", () => outgoing.writeHead(200, kept).end(body.replace(/const VERSION = "[^"]*"/, `const VERSION = "${version}"`)));
    });
    asked.on("error", () => outgoing.destroy());
    incoming.pipe(asked);
  });
  await new Promise<void>((done) => proxy.listen(0, "127.0.0.1", done));
  return {
    url: `http://127.0.0.1:${(proxy.address() as AddressInfo).port}`,
    release: (next: string) => void (version = next),
    close: () => (proxy.closeAllConnections(), proxy.close()),
  };
}

test("an open app picks up a new release and keeps what is being written", async ({ browser, baseURL }) => {
  const behind = await server(baseURL as string);
  const context = await browser.newContext({ baseURL: behind.url, serviceWorkers: "allow", viewport: { width: 390, height: 844 } });
  const page = await context.newPage();
  await login(page);
  await installed(page);
  await page.goto("/web/contacts/new");
  const name = page.getByLabel("Name", { exact: true }).first();
  await name.fill("Written before the release");

  behind.release("next");
  await page.evaluate(async () => (await navigator.serviceWorker.getRegistration("/web"))?.update());
  const notice = page.locator(".md-notice-bar");
  await expect(notice).toContainText("Save what you are writing");
  await expect(notice.getByRole("button", { name: "Update" })).toBeDisabled();
  await expect(name).toHaveValue("Written before the release");

  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(notice).toHaveText(/^A new version is ready\./);
  await Promise.all([page.waitForEvent("load"), notice.getByRole("button", { name: "Update" }).click()]);
  await expect(page.getByText("Written before the release").first()).toBeVisible();
  await expect(notice).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => caches.keys())).toContain("modora-program-next");
  await context.close();
  behind.close();
});

/** A browser with a push service that is not asked: the tests reach nothing outside. */
async function withPush(context: BrowserContext, base: string) {
  // the first notification would go to the real push service, which does not know this device:
  // the server would then forget it
  await context.route("**/rpc/mail.device/test", (route) => route.fulfill({ json: { result: true } }));
  await context.grantPermissions(["notifications"], { origin: base });
  await context.addInitScript(() => {
    const KEY = "test-push";
    const make = (endpoint: string) => ({
      endpoint,
      toJSON: () => ({
        endpoint,
        keys: {
          p256dh: "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
          auth: "BTBZMqHH6r4Tts7J_aSIgg",
        },
      }),
      unsubscribe: async () => (localStorage.removeItem(KEY), true),
    });
    Object.assign(PushManager.prototype, {
      getSubscription: async () => (localStorage.getItem(KEY) ? make(localStorage.getItem(KEY) as string) : null),
      subscribe: async () => {
        localStorage.setItem(KEY, `https://fcm.googleapis.com/fcm/send/${crypto.randomUUID()}`);
        return make(localStorage.getItem(KEY) as string);
      },
    });
  });
}

const openProfile = async (page: Page) => {
  await page.getByRole("button", { name: /^User menu/ }).click();
  await page.getByRole("button", { name: "My profile" }).click();
  return page.getByRole("region", { name: "Notifications on your devices" });
};

test("a device is told of news, listed, and forgotten after signing out", async ({ page, context, baseURL }) => {
  await withPush(context, baseURL as string);
  await login(page);
  await installed(page);
  const section = await openProfile(page);
  await section.getByRole("button", { name: "Turn on" }).click();
  await expect(section.getByRole("list", { name: "Devices" })).toContainText("this device");
  await section.getByLabel("Direct messages").uncheck();
  await page.reload();
  const again = await openProfile(page);
  await expect(again.getByText("· this device")).toBeVisible();
  await expect(again.getByLabel("Direct messages")).not.toBeChecked();
  await again.getByLabel("Direct messages").check();
  await page.keyboard.press("Escape");

  // a message of the push service, with the page elsewhere
  const browser = await context.newCDPSession(page);
  const registrations: { registrationId: string; scopeURL: string }[] = [];
  browser.on("ServiceWorker.workerRegistrationUpdated", (event) => registrations.push(...event.registrations));
  await browser.send("ServiceWorker.enable");
  await expect.poll(() => registrations.length).toBeGreaterThan(0);
  await browser.send("ServiceWorker.deliverPushMessage", {
    origin: new URL(baseURL as string).origin,
    registrationId: registrations[0]?.registrationId as string,
    data: JSON.stringify({ title: "Ana mentioned you", body: "Look at this", url: "https://elsewhere.example/x", tag: "inbox-1", unread: 1 }),
  });
  const shown = () =>
    page.evaluate(async () =>
      ((await (await navigator.serviceWorker.getRegistration("/web"))?.getNotifications()) ?? []).map((one) => [one.title, one.body, one.data.url]),
    );
  await expect.poll(shown).toEqual([["Ana mentioned you", "Look at this", "/web"]]); // only pages of Modora open

  // signing out: the server forgets the device, the browser what it knew of the user
  await page.evaluate(() => localStorage.setItem("modora.discuss.draft.1", "secret"));
  await page.getByRole("button", { name: /^User menu/ }).click();
  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page.getByLabel("Password")).toBeVisible();
  expect(await shown()).toEqual([]);
  const left = await page.evaluate(() => [...Object.keys(localStorage), ...Object.keys(sessionStorage)]);
  expect(left.filter((key) => !["modora.theme", "modora.glass"].includes(key))).toEqual([]);
  expect((await cached(page)).filter((path) => !path.startsWith("/web/static/"))).toEqual([]);
  await login(page);
  const after = await openProfile(page);
  await expect(after.getByRole("button", { name: "Turn on" })).toBeVisible();
  await expect(after.getByRole("list", { name: "Devices" })).toHaveCount(0);
});

/** The page as the installed app shows it, with the notifications the browser gives there. */
async function asApp(context: BrowserContext, base: string) {
  await withPush(context, base);
  await context.addInitScript(() => {
    const ask = window.matchMedia.bind(window);
    window.matchMedia = (query) => (query === "(display-mode: standalone)" ? ({ ...ask("all"), matches: true } as MediaQueryList) : ask(query));
  });
}

test("the installed app offers notifications, and sends the first one", async ({ page, context, baseURL }) => {
  await asApp(context, baseURL as string);
  let sent = 0;
  page.on("request", (one) => void (one.url().endsWith("/rpc/mail.device/test") && sent++));
  await login(page);
  await installed(page);
  const offer = page.locator(".md-notice-bar");
  await expect(offer).toContainText("while Modora is closed?");
  // not now: it does not ask again until somebody signs in anew
  await offer.getByRole("button", { name: "Not now" }).click();
  await expect(offer).toHaveCount(0);
  await page.reload();
  await expect(page.locator(".md-navbar")).toBeVisible();
  await page.waitForLoadState("networkidle");
  await expect(offer).toHaveCount(0);
  await page.evaluate(() => localStorage.removeItem("modora.push.later"));
  await page.reload();
  await offer.getByRole("button", { name: "Turn on" }).click();
  await expect(offer).toContainText("Notifications are on");
  expect(sent).toBe(1);
  const section = await openProfile(page);
  await expect(section.getByText("· this device")).toBeVisible();
  await section.getByRole("button", { name: "Turn off" }).click();
  await expect(section.getByRole("button", { name: "Turn on" })).toBeVisible();
});

test("a browser that cannot be told says why, and the server hears of it", async ({ page, context, baseURL }) => {
  await asApp(context, baseURL as string);
  await context.addInitScript(() => {
    PushManager.prototype.subscribe = async () => {
      throw new DOMException("push service not reached", "AbortError");
    };
  });
  const reports: string[] = [];
  page.on("request", (one) => one.url().endsWith("/web/client/error") && reports.push(one.postDataJSON().message));
  await login(page);
  await installed(page);
  const offer = page.locator(".md-notice-bar");
  await offer.getByRole("button", { name: "Turn on" }).click();
  await expect(offer).toContainText("push service not reached");
  await expect(offer.getByRole("button", { name: "Try again" })).toBeEnabled();
  await expect.poll(() => reports).toEqual(["Error: Notifications were not turned on (subscription): AbortError: push service not reached"]);
});

test("Safari on a Mac says how it installs the app", async ({ browser, baseURL }) => {
  const mac = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/19.0 Safari/605.1.15";
  const context = await browser.newContext({ baseURL, userAgent: mac, viewport: { width: 1280, height: 800 } });
  const page = await context.newPage();
  await login(page);
  await page.getByRole("button", { name: /^User menu/ }).click();
  await page.getByRole("button", { name: "Install the app" }).click();
  await expect(page.getByRole("dialog", { name: "Install the app" })).toContainText("Add to Dock");
  await context.close();
});
