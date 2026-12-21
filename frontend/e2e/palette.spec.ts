// SPDX-License-Identifier: Apache-2.0
/** PLAN P13.8, first part: Ctrl+K finds the menus the user may open, in every app. */
import { expect, type Page, test } from "@playwright/test";

async function login(page: Page, user: string) {
  await page.goto("/web");
  await page.getByLabel("Login").fill(user);
  await page.getByLabel("Password").fill(user);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-app-tile").first()).toBeVisible();
}

test.beforeEach(async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
});

test("Ctrl+K opens any menu by its name", async ({ page }) => {
  await login(page, "admin");
  await page.keyboard.press("Control+k");
  const input = page.getByRole("combobox", { name: "Search menus" });
  await expect(input).toBeFocused();
  const options = page.getByRole("listbox", { name: "Search menus" }).getByRole("option");
  await expect(options.filter({ hasText: "Contacts" }).first()).toBeVisible();

  // by the name, and by the names above it; the app is shown with it
  await input.fill("tags");
  await expect(options.first()).toContainText("Tags");
  await expect(options.first()).toContainText("Contacts › Configuration");
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/web\/contact-tags$/);
  await expect(page.locator(".md-breadcrumbs h1")).toHaveText("Contact tags");
  await expect(input).toHaveCount(0);

  // from inside an app to another one, with the mouse on the button
  await page.getByRole("button", { name: "Search menus" }).click();
  await input.fill("users");
  await options.filter({ hasText: "Users" }).first().click();
  await expect(page.locator(".md-breadcrumbs h1")).toHaveText("Users");

  // nothing found, Escape, and the shortcut again closes it
  await page.keyboard.press("Control+k");
  await input.fill("no such menu");
  await expect(page.getByText("No menu matches “no such menu”.")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(input).toHaveCount(0);
  await page.keyboard.press("Control+k");
  await expect(input).toHaveValue("");
  await page.keyboard.press("Control+k");
  await expect(input).toHaveCount(0);
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("the home screen has no search of its own; the palette closes with a tap", async ({ page }) => {
    await login(page, "admin");
    await expect(page.getByRole("searchbox")).toHaveCount(0);
    await page.getByRole("button", { name: "Search menus" }).tap();
    const input = page.getByRole("combobox", { name: "Search menus" });
    await expect(input).toBeVisible();
    const close = page.getByRole("dialog", { name: "Search menus" }).getByRole("button", { name: "Close" });
    await expect(close).toBeVisible(); // a cross, not "Esc"
    await expect(page.locator(".md-palette kbd")).toBeHidden();
    // its layout size: the palette's opening animation scales what is drawn
    expect(await close.evaluate((el) => (el as HTMLElement).offsetHeight)).toBeGreaterThanOrEqual(44);
    await close.tap();
    await expect(input).toHaveCount(0);
  });
});

test("the palette shows a user only the menus they have", async ({ page }) => {
  await login(page, "demo");
  await page.keyboard.press("Control+k");
  const input = page.getByRole("combobox", { name: "Search menus" });
  const options = page.getByRole("listbox", { name: "Search menus" }).getByRole("option");
  await input.fill("contacts");
  await expect(options.first()).toContainText("Contacts");
  await input.fill("scheduled");
  await expect(options).toHaveCount(0);
});
