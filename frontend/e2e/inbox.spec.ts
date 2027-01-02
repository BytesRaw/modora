// SPDX-License-Identifier: Apache-2.0
/** PLAN P11.3: a mention in the chatter reaches the mentioned user's inbox live (bus); P11.4: email routes. */
import { type APIRequestContext, expect, type Page, test } from "@playwright/test";

async function login(page: Page, user: string, password: string) {
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill(user);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
}

async function rpc(
  request: APIRequestContext,
  model: string,
  method: string,
  args: unknown[] = [],
  kwargs = {},
  ids: number[] = [],
) {
  const info = await (await request.get("/web/session/info")).json();
  const response = await request.post(`/rpc/${model}/${method}`, {
    headers: { "X-CSRF-Token": info.csrf_token },
    data: { ids, args, kwargs, context: {} },
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json();
}

test("a mention reaches the user's inbox live", async ({ browser }) => {
  const admin = await (await browser.newContext()).newPage();
  await login(admin, "admin", "admin");
  // the demo user may read orders: a mention only reaches users who can read the record
  const [[groupId]] = await rpc(admin.request, "auth.group", "name_search", ["Shop / User"]);
  const [[demoId]] = await rpc(admin.request, "auth.user", "name_search", ["Demo User"]);
  await rpc(admin.request, "auth.user", "write", [{ group_ids: [["link", groupId]] }], {}, [demoId]);

  const demo = await (await browser.newContext()).newPage();
  await login(demo, "demo", "demo");
  // the demo data and other tests left something to do and to read
  const todo = await rpc(demo.request, "mail.activity", "search", [[["user_id", "=", demoId]]]);
  if (todo.length) await rpc(demo.request, "mail.activity", "unlink", [], {}, todo);
  await rpc(demo.request, "mail.inbox", "mark_all_read", []);
  const bell = demo.getByRole("button", { name: /^Inbox/ });
  await expect(bell).toBeVisible();
  await expect(demo.getByTestId("inbox-unread")).toHaveCount(0);

  // the admin mentions the demo user on an order
  await admin.locator(".md-app-tile", { hasText: "Shop" }).click();
  await admin.locator("tr.md-record").first().click();
  await expect(admin).toHaveURL(/\/web\/[^/]+\/\d+$/);
  const orderUrl = admin.url();
  await admin.getByRole("button", { name: "Send message" }).click();
  const composer = admin.getByRole("textbox", { name: "Message" });
  await composer.fill("Please check this, @Demo");
  await admin.getByRole("option", { name: "@Demo User" }).click();
  await expect(composer).toHaveValue("Please check this, @Demo User ");
  await admin.getByRole("button", { name: "Send", exact: true }).click();
  await expect(admin.locator(".md-message-body", { hasText: "Please check this" })).toBeVisible();

  // the demo user's badge counts it without a reload; a banner brings it, in a live region
  // screen readers announce
  await expect(demo.getByTestId("inbox-unread")).toHaveText("1");
  const news = demo.getByRole("region", { name: "News" });
  await expect(news).toHaveAttribute("aria-live", "polite");
  const banner = news.getByRole("article", { name: "Administrator mentioned you" });
  await expect(banner).toContainText("Please check this");
  await expect(banner.getByRole("button", { name: "Open" })).toBeVisible();
  await banner.getByRole("button", { name: "Dismiss" }).click();
  await expect(banner).toBeHidden();
  // and the panel lists it; the item opens the order
  await bell.click();
  await expect(demo.getByRole("tab", { name: /Inbox/ })).toHaveAttribute("aria-selected", "true");
  const item = demo.locator(".md-inbox-item", { hasText: "Please check this" });
  await expect(item).toContainText("Administrator mentioned you");
  await item.click();
  await expect(demo).toHaveURL(orderUrl);
  await expect(demo.getByTestId("inbox-unread")).toHaveCount(0);

  // following: the demo user follows the order
  await demo.getByRole("button", { name: "Follow", exact: true }).click();
  await expect(demo.getByRole("button", { name: "Following" })).toBeVisible();
});

test("what comes while the page connects is there too", async ({ browser }) => {
  const admin = await (await browser.newContext()).newPage();
  await login(admin, "admin", "admin");
  const [[demoId]] = await rpc(admin.request, "auth.user", "name_search", ["Demo User"]);

  const demo = await (await browser.newContext()).newPage();
  await login(demo, "demo", "demo");
  let connect = () => {};
  const told = new Promise<void>((resolve) => (connect = resolve));
  await demo.routeWebSocket(/\/websocket/, (page) => {
    const server = page.connectToServer();
    page.onMessage(async (frame) => {
      await told; // the server hears late which channels the page follows
      server.send(frame);
    });
  });
  await demo.goto("/web");
  await demo.getByRole("button", { name: /^Inbox/ }).click();
  const panel = demo.getByRole("dialog", { name: "Notifications" });
  await expect(panel.locator(".md-inbox-item").first()).toBeVisible(); // loaded
  const summary = `Look at this ${Date.now().toString(36)}`;
  await rpc(admin.request, "mail.activity", "create", [{ res_model: "contact.contact", res_id: 1, user_id: demoId, summary }]);
  await demo.waitForTimeout(1_500); // longer than the bus needs to read it
  await expect(panel.locator(".md-inbox-item", { hasText: summary })).toHaveCount(0);
  connect();
  await expect(panel.locator(".md-inbox-item", { hasText: summary })).toBeVisible();
});

test("an email route is set up in Settings", async ({ page }) => {
  await login(page, "admin", "admin");
  await page.goto("/web/email-routes/new");
  await page.getByRole("textbox", { name: "Address" }).fill("Orders@Example.com");
  await page.getByRole("textbox", { name: "Model" }).fill("shop.order");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.locator(".md-form-title")).toHaveText("orders@example.com");
});
