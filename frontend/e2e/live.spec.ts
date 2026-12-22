// SPDX-License-Identifier: Apache-2.0
/** PLAN P13.9: two people on the same records see each other and each other's changes, and
 * nobody saves over what they have not seen. */
import { type Browser, expect, type Page, test } from "@playwright/test";
import { rpc } from "./rpc";

test.use({ actionTimeout: 8_000 });

async function signedIn(browser: Browser, user: string): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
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

/** Fill a field and leave it: that commits what was typed. */
async function type(page: Page, name: string, text: string) {
  await field(page, name).fill(text);
  await field(page, name).press("Tab");
}

const field = (page: Page, name: string) => page.locator(`#f-${name} input`).first();

test("two browsers on one record see each other, and the second save is refused", async ({ browser }) => {
  const admin = await signedIn(browser, "admin");
  const demo = await signedIn(browser, "demo");
  const mark = `Live ${Date.now().toString(36)}`;
  const [id]: number[] = await rpc(admin.request, "contact.contact", "create", [[{ name: mark, phone: "+33 1 11 11 11 11" }]]);
  try {
    await admin.goto(`/web/contacts/${id}`);
    await expect(field(admin, "name")).toHaveValue(mark);
    await expect(admin.locator(".md-presence")).toHaveCount(0); // nobody else yet
    await demo.goto(`/web/contacts/${id}`);
    await expect(admin.getByRole("status", { name: "Demo User has this open too" })).toBeVisible();
    await expect(demo.getByRole("status", { name: "Administrator has this open too" })).toBeVisible();

    // a change shows in the other form when nothing is being edited there
    await type(admin, "function", "Director");
    await admin.getByRole("button", { name: "Save", exact: true }).click();
    await expect(field(demo, "function")).toHaveValue("Director");

    // both edit: the first save goes through, the second is refused and shows the first
    await type(demo, "email", "live@example.com");
    await field(demo, "function").fill("Buyer"); // still being typed when the other saves
    await type(admin, "function", "Owner");
    await admin.getByRole("button", { name: "Save", exact: true }).click();
    await expect(demo.getByText("Someone changed this record while you were editing it.")).toBeVisible();
    await expect(field(demo, "function")).toHaveValue("Buyer"); // what was typed stays
    await field(demo, "function").press("Tab");
    await demo.getByRole("button", { name: "Save", exact: true }).click();
    const dialog = demo.getByRole("dialog", { name: "Administrator changed this record" });
    await expect(dialog.getByRole("row", { name: /Job position/ })).toContainText("OwnerBuyer");
    const stored = async () => (await rpc(admin.request, "contact.contact", "read", [["function", "email"]], [id]))[0];
    expect((await stored()).function).toBe("Owner");
    await dialog.getByRole("button", { name: "Save mine too" }).click();
    await expect(dialog).toHaveCount(0);
    await expect.poll(stored).toMatchObject({ function: "Buyer", email: "live@example.com" });
    await expect(field(admin, "function")).toHaveValue("Buyer");

    // leaving is seen too
    await demo.goto("/web");
    await expect(admin.locator(".md-presence")).toHaveCount(0);
  } finally {
    await rpc(admin.request, "contact.contact", "unlink", [], [id]);
    await admin.context().close();
    await demo.context().close();
  }
});

test("an open list shows what others add and change", async ({ browser }) => {
  const admin = await signedIn(browser, "admin");
  const demo = await signedIn(browser, "demo");
  const mark = `Aaa ${Date.now().toString(36)}`;
  await demo.goto("/web/contacts?view=list");
  await expect(demo.locator("tr.md-record").first()).toBeVisible();
  const [id]: number[] = await rpc(admin.request, "contact.contact", "create", [[{ name: mark }]]);
  const row = demo.locator("tr.md-record", { hasText: mark });
  await expect(row).toBeVisible();
  await rpc(admin.request, "contact.contact", "write", [{ city: "Lyon" }], [id]);
  await expect(row).toContainText("Lyon");
  await rpc(admin.request, "contact.contact", "unlink", [], [id]);
  await expect(row).toHaveCount(0);
  await admin.context().close();
  await demo.context().close();
});
