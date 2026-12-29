// SPDX-License-Identifier: Apache-2.0
/** P18.9: an error is found and understood in the client, and so are somebody's rights. */
import { expect, type Page, test } from "@playwright/test";
import { rpc } from "./rpc";

async function login(page: Page) {
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
}

const shots = process.env.MODORA_SHOTS;

test("an error of the browser is found in Settings, and put aside", async ({ page }) => {
  test.setTimeout(90_000);
  await login(page);
  const message = `Broken on purpose ${Date.now().toString(36).replace(/\d/g, "x")}`;
  // while the page starts: the session is not there yet, and the error waits for it
  await page.route("**/web/session/info", async (route) => {
    await new Promise((done) => setTimeout(done, 1_500));
    await route.continue();
  });
  // the page is loaded before the client runs, which waits for its language
  const started = page.waitForRequest("**/web/session/info");
  await page.goto("/web/contacts");
  await started;
  await page.evaluate((text) => {
    setTimeout(() => {
      throw new Error(text);
    });
  }, message);
  await expect(page.locator(".md-navbar")).toBeVisible();
  await page.unroute("**/web/session/info");
  await expect
    .poll(async () => (await rpc(page.request, "sys.error", "search", [[["message", "ilike", message]]])).length)
    .toBe(1);
  await page.goto("/web/settings");
  await page.getByRole("navigation", { name: "Menu" }).getByRole("link", { name: "Errors" }).click();
  await page.getByRole("row", { name: message }).click();
  await expect(page.getByText("It happened in the browser.")).toBeVisible();
  await expect(page.getByText("/web/contacts").first()).toBeVisible();
  if (shots) await page.screenshot({ path: `${shots}/error.png` });
  await page.getByRole("button", { name: "Done", exact: true }).click();
  await expect(page.getByRole("button", { name: "Done", exact: true })).toBeHidden();
  await page.goto("/web/errors");
  await expect(page.locator(".md-breadcrumbs h1")).toHaveText("Errors");
  await expect(page.getByRole("row", { name: message })).toHaveCount(0);
});

test("what a user may do, and which rule says so", async ({ page }) => {
  await login(page);
  await page.goto("/web/rights-of-a-user");
  const user = page.getByRole("combobox", { name: "User" });
  await user.fill("Demo");
  await page.getByRole("option", { name: "Demo User" }).first().click();
  await page.getByLabel("Records").selectOption({ label: "Audit Event" });
  await expect(page.getByText("Demo User is in none of the groups that may:").first()).toBeVisible();
  await page.getByLabel("Records").selectOption({ label: "Contact" });
  await expect(page.getByText(/^Yes/).first()).toBeVisible();
  if (shots) await page.screenshot({ path: `${shots}/rights.png` });
});
