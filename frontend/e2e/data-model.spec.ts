// SPDX-License-Identifier: Apache-2.0
/** PLAN P18.1 and P18.2: from a field on a form to its definition, access rules changed from
 * the menu, and what every record can do (duplicate, archive, restore, details). */
import { expect, type Page, test } from "@playwright/test";
import { rpc } from "./rpc";

const NAMES = ["Duplicated Dora"];

async function login(page: Page, user = "admin") {
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill(user);
  await page.getByLabel("Password").fill(user);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
}

async function removeContacts(page: Page) {
  const left: { id: number }[] = await rpc(page.request, "contact.contact", "search_read", [[["name", "in", NAMES], ["active", "in", [true, false]]], ["name"]]);
  if (left.length) await rpc(page.request, "contact.contact", "unlink", [], left.map((record) => record.id));
}

test("an administrator goes from a field to its definition and the module it comes from", async ({ page }) => {
  await login(page);
  await page.getByRole("button", { name: "User menu" }).click();
  await page.getByRole("button", { name: "My profile" }).click();
  await page.getByRole("switch", { name: "Developer details" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("dialog")).toBeHidden();
  try {
    await page.goto("/web/contacts");
    await page.locator(".md-card").first().click();
    await page.getByRole("button", { name: "Details of Email" }).hover();
    const card = page.locator(".md-developer");
    await expect(card).toContainText("contact.contact");
    await expect(card.locator("dt", { hasText: "Module" }).locator("+ dd")).toHaveText("contact");
    await card.getByRole("button", { name: "email", exact: true }).click();
    await expect(page).toHaveURL(/\/model-fields\/\d+$/);
    await expect(page.locator("#f-module")).toContainText("contact");
    // the screen itself: its model, with everything that belongs to it
    await page.goBack();
    await expect(page.getByRole("button", { name: "Details of Email" })).toBeVisible(); // the contact is back
    await page.getByRole("button", { name: "Details of this screen" }).click();
    await page.locator(".md-developer").getByRole("button", { name: "contact.contact", exact: true }).click();
    await expect(page).toHaveURL(/\/models\/\d+$/);
    await page.getByRole("tab", { name: "Views" }).click();
    await expect(page.locator(".md-page")).toContainText("contact.contact_form");
    await page.getByRole("button", { name: "Records" }).click();
    await expect(page).toHaveURL(/model-contact\.contact$/);
    await expect(page.locator("tr.md-record").first()).toBeVisible();
  } finally {
    await rpc(page.request, "sys.user_setting", "set_mine", ["developer", null]);
  }
});

test("changing an access rule from the menu takes effect at the next request", async ({ page, browser }) => {
  await login(page);
  const other = await (await browser.newContext()).newPage();
  await login(other, "demo");
  await other.goto("/web/model-contact.tag");
  await expect(other.locator("tr.md-record").first()).toBeVisible();
  const rules: { id: number }[] = await rpc(page.request, "sys.access", "search_read", [[["model", "=", "contact.tag"], ["operations", "like", "r"]], ["name"]]);
  try {
    for (const rule of rules) {
      await page.goto(`/web/access-rules/${rule.id}`);
      await page.getByRole("switch", { name: "Active" }).click();
      await page.getByRole("button", { name: "Save" }).click();
      await expect(page.getByRole("button", { name: "Save" })).toBeHidden();
    }
    await other.reload();
    await expect(other.locator(".md-error").first()).toContainText(/not allowed/i);
  } finally {
    await rpc(page.request, "sys.access", "write", [{ active: true }], rules.map((rule) => rule.id));
    await other.context().close();
  }
});

test("a record is duplicated, archived and restored from its form", async ({ page }) => {
  await login(page);
  await removeContacts(page);
  const [id]: number[] = await rpc(page.request, "contact.contact", "create", [{ name: "Duplicated Dora", email: "dora@example.com" }]);
  try {
    await page.goto(`/web/contacts/${id}`);
    const more = page.getByRole("button", { name: "More", exact: true });
    await more.click();
    await page.getByRole("menuitem", { name: "Duplicate" }).click();
    await expect(page).not.toHaveURL(new RegExp(`/contacts/${id}$`));
    await expect(page).toHaveURL(/\/contacts\/\d+$/);
    await expect(page.getByLabel("Email", { exact: true })).toHaveValue("dora@example.com");

    await more.click();
    await page.getByRole("menuitem", { name: "Archive" }).click();
    await expect(page.getByText("Archived", { exact: true }).first()).toBeVisible();
    await more.click();
    await page.getByRole("menuitem", { name: "Restore" }).click();
    await more.click();
    await expect(page.getByRole("menuitem", { name: "Archive" })).toBeVisible();
    await page.getByRole("menuitem", { name: "Record details" }).click();
    await expect(page.getByRole("dialog")).toContainText("contact.contact");
    await expect(page.getByRole("dialog").locator("dt", { hasText: "Created" }).locator("+ dd")).not.toHaveText("Not recorded");
  } finally {
    await removeContacts(page);
  }
});

test("a menu opened again right after a quick choice stays open", async ({ page }) => {
  await login(page);
  await page.goto("/web/contacts");
  await page.locator(".md-card").first().click();
  await expect(page.getByRole("button", { name: "More", exact: true })).toBeVisible();
  const menu = page.getByRole("menu", { name: "More" });
  for (const pause of [0, 30, 80]) {
    // in the page: choosing while the menu still unfolds is too quick for the test's own clicks
    await page.evaluate(async (pause) => {
      const press = (element: Element) => {
        const init = { bubbles: true, cancelable: true, button: 0 };
        element.dispatchEvent(new PointerEvent("pointerdown", init));
        element.dispatchEvent(new PointerEvent("pointerup", init));
        element.dispatchEvent(new MouseEvent("click", init));
      };
      const button = document.querySelector(".md-form-more") as Element;
      const item = () => [...document.querySelectorAll("[role=menuitem]")].find((found) => found.textContent === "Copy link");
      press(button);
      while (!item()) await new Promise((done) => setTimeout(done, 1));
      press(item() as Element);
      await new Promise((done) => setTimeout(done, pause));
      press(button);
      await new Promise((done) => setTimeout(done, 700)); // longer than the menu takes to unfold
    }, pause);
    await expect(menu).toHaveAttribute("data-state", "open");
    await page.keyboard.press("Escape");
    await expect(menu).toBeHidden();
  }
});
