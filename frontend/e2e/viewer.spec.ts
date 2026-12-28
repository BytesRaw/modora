// SPDX-License-Identifier: Apache-2.0
/** Files of a conversation open over it; news reaches who has another window in front of them; a
 * page whose session has ended says so. */
import { type Browser, expect, type Page, test } from "@playwright/test";
import { rpc } from "./rpc";

// the whole browser: the small one for tests shows no PDF
test.use({ channel: "chromium" });

const PDF = Buffer.from(
  "%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF",
);

async function signedIn(browser: Browser, user: string, prepare?: () => void): Promise<Page> {
  const context = await browser.newContext();
  if (prepare) await context.addInitScript(prepare);
  const page = await context.newPage();
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill(user);
  await page.getByLabel("Password").fill(user);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-app-tile").first()).toBeVisible();
  return page;
}

/** The direct conversation of the two, as `page`'s user sees it. */
async function directRoom(page: Page, other: string): Promise<number> {
  const [{ id }] = await rpc(page.request, "auth.user", "search_read", [[["login", "=", other]], ["id"]]);
  return rpc(page.request, "discuss.room", "open_direct", [[id]]);
}

test("pictures, texts and PDFs open over the conversation", async ({ browser }) => {
  const page = await signedIn(browser, "admin");
  await page.goto(`/web/discuss/${await directRoom(page, "demo")}`);
  for (const file of [
    { name: "map.png", mimeType: "image/png", buffer: await page.screenshot() },
    { name: "seats.txt", mimeType: "text/plain", buffer: Buffer.from("seat 12 <b>") },
    { name: "ticket.pdf", mimeType: "application/pdf", buffer: PDF },
    { name: "table.zip", mimeType: "application/zip", buffer: Buffer.from("PK") },
  ]) {
    const sent = page.waitForResponse("**/web/upload");
    await page.getByLabel("Files to send").setInputFiles(file);
    await sent;
  }
  await expect(page.getByRole("button", { name: "Leave out table.zip" })).toBeVisible();
  await page.getByRole("textbox", { name: /^Message / }).press("Enter");
  const message = page.getByRole("log", { name: "Messages" }).locator(".md-talk-message", { hasText: "seats.txt" }).last();
  const address = page.url();
  await message.getByRole("img", { name: "map.png" }).click();
  const viewer = page.getByRole("dialog");
  await expect(viewer.getByRole("heading", { name: "map.png" })).toBeVisible();
  await expect(viewer.getByRole("img", { name: "map.png" })).toBeVisible();
  await expect(viewer.getByRole("button", { name: "Previous file" })).toBeDisabled();
  if (process.env.MODORA_SHOTS) await page.screenshot({ path: `${process.env.MODORA_SHOTS}/viewer-image.png` });
  // all of it is on the screen, and in its full size after a press
  const picture = viewer.getByRole("img", { name: "map.png" });
  const fits = async () => {
    const [box, screen] = [await picture.boundingBox(), page.viewportSize()];
    return Boolean(box && screen && box.x >= 0 && box.y >= 60 && box.x + box.width <= screen.width && box.y + box.height <= screen.height);
  };
  expect(await fits()).toBe(true);
  await picture.click();
  await expect(viewer.getByRole("button", { name: "Fit to the screen" })).toBeVisible();
  expect((await picture.boundingBox())?.width).toBeCloseTo(1280, 0);
  await viewer.getByRole("button", { name: "Fit to the screen" }).press("Enter");
  // larger with the wheel, at the point it is over; then moved by dragging
  await expect.poll(fits).toBe(true);
  const small = (await picture.boundingBox())!;
  const at = { x: small.x + small.width / 4, y: small.y + small.height / 4 };
  await page.mouse.move(at.x, at.y);
  for (let i = 0; i < 4; i++) await page.mouse.wheel(0, -100);
  await expect.poll(async () => (await picture.boundingBox())!.width / small.width).toBeGreaterThan(2);
  const large = (await picture.boundingBox())!;
  expect((at.x - large.x) / large.width).toBeCloseTo(0.25, 1);
  expect((at.y - large.y) / large.height).toBeCloseTo(0.25, 1);
  if (process.env.MODORA_SHOTS) await page.screenshot({ path: `${process.env.MODORA_SHOTS}/viewer-zoomed.png` });
  await page.mouse.down();
  await page.mouse.move(at.x - 60, at.y - 30, { steps: 4 });
  await page.mouse.up();
  const moved = (await picture.boundingBox())!;
  expect([Math.round(large.x - moved.x), Math.round(large.y - moved.y)]).toEqual([60, 30]);
  expect(moved.width).toBeCloseTo(large.width, 0); // a drag is no press
  await viewer.getByRole("button", { name: "Fit to the screen" }).press("Enter");
  await expect.poll(fits).toBe(true);
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(fits).toBe(true);
  if (process.env.MODORA_SHOTS) await page.screenshot({ path: `${process.env.MODORA_SHOTS}/viewer-phone.png` });
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.keyboard.press("ArrowRight");
  await expect(viewer.locator("pre")).toHaveText("seat 12 <b>");
  if (process.env.MODORA_SHOTS) await page.screenshot({ path: `${process.env.MODORA_SHOTS}/viewer-text.png` });
  await viewer.getByRole("button", { name: "Next file" }).click();
  await expect(viewer.locator("iframe[title='ticket.pdf']")).toBeVisible();
  await expect(viewer.getByRole("button", { name: "Next file" })).toBeDisabled(); // the archive is only downloaded
  if (process.env.MODORA_SHOTS) await page.waitForTimeout(1_000).then(() => page.screenshot({ path: `${process.env.MODORA_SHOTS}/viewer-pdf.png` }));
  await viewer.getByRole("button", { name: "Close" }).click();
  await expect(viewer).toHaveCount(0);
  expect(page.url()).toBe(address);
  expect(page.context().pages()).toHaveLength(1);
  const saved = page.waitForEvent("download");
  await message.getByRole("link", { name: /table\.zip/ }).click();
  expect((await saved).suggestedFilename()).toBe("table.zip");
  await page.context().close();
});

test("who has another window in front of them is told at once", async ({ browser }) => {
  const admin = await signedIn(browser, "admin");
  const demo = await signedIn(browser, "demo", () => {
    const page = window as unknown as { elsewhere: boolean; told: string[] };
    page.elsewhere = false;
    page.told = [];
    document.hasFocus = () => !page.elsewhere;
    window.Notification = class {
      static permission = "granted";
      static requestPermission = async () => "granted";
      close() {}
      constructor(title: string, options: { body: string }) {
        page.told.push(`${title}: ${options.body}`);
      }
    } as unknown as typeof Notification;
  });
  const told = () => demo.evaluate(() => (window as unknown as { told: string[] }).told);
  const room = await directRoom(admin, "demo");
  await demo.goto("/web/contacts");
  await expect(demo.getByRole("button", { name: /^Chat/ })).toBeVisible();
  const say = (text: string) => rpc(admin.request, "discuss.room", "post", [text], [room]);
  const banner = demo.getByRole("article", { name: "Administrator" });
  await say("First");
  await expect(banner.filter({ hasText: "First" })).toBeVisible();
  expect(await told()).toEqual([]); // they see the banner
  await demo.evaluate(() => {
    (window as unknown as { elsewhere: boolean }).elsewhere = true;
    window.dispatchEvent(new Event("blur"));
  });
  await say("Second");
  await expect.poll(told).toEqual(["Administrator: Second"]);
  await admin.context().close();
  await demo.context().close();
});

test("a page whose session has ended says so", async ({ browser }) => {
  const page = await signedIn(browser, "demo");
  await page.goto("/web/contacts");
  await expect(page.getByRole("button", { name: /^Chat/ })).toBeVisible();
  await page.context().clearCookies(); // as when it is ended elsewhere, or ran out
  await page.getByRole("link", { name: "Industries" }).click();
  const bar = page.locator(".md-notice-bar", { hasText: "signed out here" });
  await expect(bar).toBeVisible({ timeout: 20_000 });
  if (process.env.MODORA_SHOTS) await page.screenshot({ path: `${process.env.MODORA_SHOTS}/signed-out.png` });
  await bar.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByLabel("Password")).toBeVisible();
  await page.context().close();
});
