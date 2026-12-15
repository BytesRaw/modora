// SPDX-License-Identifier: Apache-2.0
/** The shell: the apps home, the sidebar of an app, the user menu, the profile and the theme. */
import { expect, type Page, test } from "@playwright/test";

async function login(page: Page, user: string, password: string) {
  await page.goto("/web");
  await page.getByLabel("Login").fill(user);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
}

test.beforeEach(async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
});

test("the apps button goes home; the sidebar opens an app's menus", async ({ page }) => {
  await login(page, "admin", "admin");
  await page.locator(".md-app-tile", { hasText: "Contacts" }).click();
  await expect(page.locator(".md-breadcrumbs h1")).toHaveText("Contacts");
  const sidebar = page.getByRole("navigation", { name: "Menu" });
  await sidebar.getByRole("link", { name: "Tags" }).click();
  await expect(page.locator(".md-breadcrumbs h1")).toHaveText("Contact tags");
  await expect(sidebar.getByRole("link", { name: "Tags" })).toHaveAttribute("aria-current", "page");
  // sections fold
  await sidebar.getByRole("button", { name: "Configuration" }).click();
  await expect(sidebar.getByRole("link", { name: "Tags" })).toBeHidden();

  await page.getByRole("link", { name: "Apps" }).click();
  await expect(page).toHaveURL(/\/web$/);
  await expect(page.locator(".md-app-tile", { hasText: "Contacts" })).toBeVisible();
  await expect(page.locator(".md-app-tile", { hasText: "Settings" })).toBeVisible();
  // app icons: SVG files of the addons' static folders, drawn on the tiles
  for (const [app, file] of [["Contacts", "contact/icons/app.svg"], ["Settings", "base/icons/settings.svg"]]) {
    await expect(page.locator(".md-app-tile", { hasText: app }).locator(".md-app-glyph")).toBeVisible();
    const icon = await page.request.get(`/web/static/${file}`);
    expect(icon.ok()).toBe(true);
    expect(icon.headers()["content-type"]).toContain("image/svg+xml");
  }
});

test("addresses name the actions opened in turn and survive a reload", async ({ page }) => {
  await login(page, "admin", "admin");
  await page.locator(".md-app-tile", { hasText: "Contacts" }).click();
  await expect(page).toHaveURL(/\/web\/contacts$/);
  await page.locator(".md-switcher").getByRole("button", { name: "List" }).click();
  await expect(page).toHaveURL(/\/web\/contacts\?view=list$/);
  await page.locator("tr.md-record", { hasText: "Jonas Weber" }).click();
  await expect(page).toHaveURL(/\/web\/contacts\/\d+$/);
  const contact = new URL(page.url()).pathname;

  // a second action opened from the record: both stay in the address and the breadcrumbs
  await page.goto(`${contact}/contact-tags`);
  const crumbs = page.locator(".md-breadcrumbs");
  await expect(crumbs.locator("h1")).toHaveText("Contact tags");
  await expect(crumbs.getByRole("button")).toHaveText(["Contacts", "Jonas Weber"]);
  await page.locator("tr.md-record", { hasText: "VIP" }).click();
  await expect(page).toHaveURL(new RegExp(`${contact}/contact-tags/\\d+$`));
  await page.reload();
  await expect(crumbs.getByRole("button")).toHaveText(["Contacts", "Jonas Weber", "Contact tags"]);
  await expect(page.getByLabel("Name", { exact: true })).toHaveValue("VIP");
  await crumbs.getByRole("button", { name: "Jonas Weber" }).click();
  await expect(page).toHaveURL(new RegExp(`${contact}$`));
  await expect(page.locator(".md-form-title")).toHaveText("Jonas Weber");
  // the sidebar follows the first action
  const sidebar = page.getByRole("navigation", { name: "Menu" });
  await expect(sidebar.getByRole("link", { name: "Contacts" })).toHaveAttribute("aria-current", "page");

  // new records, ids and external ids work as addresses too
  await page.goto("/web/contacts/new");
  await expect(page.locator(".md-form-title")).toHaveText("New");
  await page.goto("/web/contact.action_tags");
  await expect(crumbs.locator("h1")).toHaveText("Contact tags");
  await page.goto("/web/no-such-action");
  await expect(page.getByRole("alert")).toContainText("not found");
});

test("the profile changes the user's preferences, theme and password", async ({ page }) => {
  await login(page, "demo", "demo");
  const html = page.locator("html");

  // the theme from the user menu applies at once and is kept across reloads
  await page.getByRole("button", { name: "User menu" }).click();
  await page.getByRole("menuitemradio", { name: "Dark" }).click();
  await expect(html).toHaveAttribute("data-theme", "dark");
  await page.reload();
  await expect(html).toHaveAttribute("data-theme", "dark");
  await expect(html).toHaveAttribute("data-night", "");

  // clear or tinted glass, next to the theme
  await expect(html).toHaveAttribute("data-glass", "clear");
  await page.getByRole("button", { name: "User menu" }).click();
  await page.getByRole("menuitemradio", { name: "Tinted glass" }).click();
  await expect(html).toHaveAttribute("data-glass", "tinted");
  await page.reload();
  await expect(html).toHaveAttribute("data-glass", "tinted");

  // the profile dialog
  await page.getByRole("button", { name: "User menu" }).click();
  await page.getByRole("menuitem", { name: "My profile" }).click();
  const dialog = page.getByRole("dialog", { name: "My profile" });
  await expect(dialog).toBeVisible();
  await dialog.getByLabel("Name", { exact: true }).fill("Demo Person");
  await dialog.getByLabel("Email", { exact: true }).fill("demo.person@example.com");
  await dialog.getByLabel("Notifications").selectOption("Daily digest"); // the mail module's choice
  await dialog.getByText("Light", { exact: true }).click();
  await expect(html).toHaveAttribute("data-theme", "light"); // previewed
  await expect(html).not.toHaveAttribute("data-night", "");
  await dialog.getByText("Clear", { exact: true }).click();
  await expect(html).toHaveAttribute("data-glass", "clear");
  await dialog.getByRole("button", { name: "Save" }).click();
  await expect(dialog).toBeHidden();
  await expect(page.locator(".md-user-name")).toHaveText("Demo Person");
  await page.reload();
  await expect(html).toHaveAttribute("data-theme", "light");
  await expect(html).toHaveAttribute("data-glass", "clear");
  await expect(page.locator(".md-user-name")).toHaveText("Demo Person");

  // a theme previewed and cancelled is dropped
  await page.getByRole("button", { name: "User menu" }).click();
  await page.getByRole("menuitem", { name: "My profile" }).click();
  await expect(dialog.getByLabel("Notifications")).toHaveValue("digest");
  await dialog.getByText("Dark", { exact: true }).click();
  await expect(html).toHaveAttribute("data-theme", "dark");
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(html).toHaveAttribute("data-theme", "light");

  // password: a mismatch is refused, then changed and changed back
  await page.getByRole("button", { name: "User menu" }).click();
  await page.getByRole("menuitem", { name: "My profile" }).click();
  const password = dialog.getByRole("form", { name: "Change password" });
  await password.getByLabel("Current password").fill("demo");
  await password.getByLabel("New password", { exact: true }).fill("demo-2");
  await password.getByLabel("Confirm new password").fill("demo-3");
  await password.getByRole("button", { name: "Change password" }).click();
  await expect(password.getByRole("alert")).toHaveText("The new passwords do not match.");
  await password.getByLabel("Confirm new password").fill("demo-2");
  await password.getByRole("button", { name: "Change password" }).click();
  await expect(password.getByRole("status")).toContainText("Password changed");
  await password.getByLabel("Current password").fill("demo-2");
  await password.getByLabel("New password", { exact: true }).fill("demo");
  await password.getByLabel("Confirm new password").fill("demo");
  await password.getByRole("button", { name: "Change password" }).click();
  await expect(password.getByRole("status")).toContainText("Password changed");

  // back to the defaults for other tests
  await dialog.getByLabel("Name", { exact: true }).fill("Demo User");
  await dialog.getByText("System", { exact: true }).click();
  await dialog.getByRole("button", { name: "Save" }).click();
  await expect(dialog).toBeHidden();
  await expect(html).not.toHaveAttribute("data-theme", /.+/);
});
