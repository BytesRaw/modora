// SPDX-License-Identifier: Apache-2.0
/** A list keeps what the user set on it (filters, groupings, sorting, page, open groups)
 * while they are in a record or another action; custom filters and groupings (PLAN P13.11). */
import { expect, type Page, test } from "@playwright/test";

async function login(page: Page) {
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-app-tile").first()).toBeVisible();
}

test.beforeEach(async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
  await login(page);
});

const panel = (page: Page) => page.getByRole("button", { name: "Filters and grouping" });
const facets = (page: Page) => page.locator(".md-facet");
const rows = (page: Page) => page.locator("tr.md-record");
const crumbs = (page: Page) => page.locator(".md-breadcrumbs");

test("filters, sorting and page are there again after a record, a reload and another app", async ({ page }) => {
  await page.locator(".md-app-tile", { hasText: "Contacts" }).click();
  await page.locator(".md-switcher").getByRole("radio", { name: "List" }).click();
  await panel(page).click();
  await page.getByRole("checkbox", { name: "Companies" }).click();
  await page.keyboard.press("Escape");
  await page.getByRole("searchbox", { name: "Search" }).fill("e");
  await page.keyboard.press("Enter");
  await page.locator("thead").getByRole("button", { name: "Email" }).click();
  await page.locator("thead").getByRole("button", { name: "Email" }).click();
  const pager = page.getByRole("group", { name: "Pager" });
  await pager.getByRole("button", { name: /^Records/ }).click();
  await pager.getByLabel("Records shown").fill("2-3");
  await page.keyboard.press("Enter");
  await expect(rows(page)).toHaveCount(2);
  const expectKept = async () => {
    await expect(facets(page)).toHaveCount(2);
    await expect(facets(page).first()).toContainText("Companies");
    await expect(pager).toContainText("2-3");
    await expect(rows(page).locator("td:nth-child(2)")).toHaveText(names);
  };
  const names = await rows(page).locator("td:nth-child(2)").allTextContents();

  // the breadcrumb, then the browser's back button
  await rows(page).first().click();
  await expect(page.locator(".md-form-title")).toHaveText(names[0]);
  await crumbs(page).getByRole("button", { name: "Contacts" }).click();
  await expectKept();
  await rows(page).first().click();
  await expect(page.locator(".md-form-title")).toHaveText(names[0]);
  await page.goBack();
  await expectKept();
  await page.reload();
  await expectKept();

  // another app and back
  await page.keyboard.press("Control+k");
  await page.getByRole("combobox", { name: "Search everything" }).fill("users");
  await page.keyboard.press("Enter");
  await expect(crumbs(page).locator("h1")).toHaveText("Users");
  await expect(facets(page)).toHaveCount(0);
  await page.goBack();
  await expectKept();

  // removing a filter is kept too; the menu opens the list afresh
  await facets(page).first().getByRole("button", { name: "Remove facet" }).click();
  await expect(facets(page)).toHaveCount(1);
  await expect(pager).toContainText("1-"); // another search starts at its first page
  await rows(page).first().click();
  await page.goBack();
  await expect(facets(page)).toHaveCount(1);
  await page.getByRole("navigation", { name: "Menu" }).getByRole("link", { name: "Contacts" }).click();
  await expect(facets(page)).toHaveCount(0);
});

test("open groups and the view are kept through an action opened from a record", async ({ page }) => {
  await page.goto("/web/contacts?view=list");
  await panel(page).click();
  await page.getByRole("checkbox", { name: "Country" }).click();
  await page.keyboard.press("Escape");
  const group = page.locator(".md-group-header").first();
  await group.click();
  await rows(page).first().click();
  await expect(page.locator(".md-form-title")).toBeVisible();

  // an action on top of the record: its breadcrumbs lead back to the list as it was
  const tags = `${new URL(page.url()).pathname}/contact-tags`;
  await crumbs(page).getByRole("button", { name: "Contacts" }).click();
  await expect(page).toHaveURL(/view=list/);
  await expect(facets(page)).toContainText("Country");
  await expect(group).toHaveAttribute("aria-expanded", "true");
  await expect(rows(page).first()).toBeVisible();

  // an address opened by hand starts afresh
  await page.goto(tags);
  await expect(crumbs(page).locator("h1")).toHaveText("Contact tags");
  await crumbs(page).getByRole("button", { name: "Contacts" }).click();
  await expect(facets(page)).toHaveCount(0);
});

test("a custom filter and custom groups, saved as a favourite", async ({ page }) => {
  await page.goto("/web/shop-orders?view=list");
  await expect(rows(page).first()).toBeVisible();
  const all = await rows(page).count();

  await panel(page).click();
  await page.getByRole("button", { name: "Custom filter…" }).click();
  const dialog = page.getByRole("dialog", { name: "Custom filter" });
  const rule = (n: number) => dialog.getByRole("group", { name: `Rule ${n}` });
  await rule(1).getByLabel("Field").selectOption({ label: "Customer" });
  await rule(1).getByLabel("Condition").selectOption({ label: "is" });
  const value = rule(1).getByRole("combobox", { name: "Value" });
  await value.click();
  const customer = page.getByRole("listbox", { name: "Value" }).getByRole("option").first();
  await expect(customer).toBeVisible();
  await customer.click();
  await dialog.getByRole("button", { name: "Add a rule" }).click();
  await rule(2).getByLabel("Field").selectOption({ label: "Total" });
  await rule(2).getByLabel("Condition").selectOption({ label: "is at least" });
  await rule(2).getByLabel("Value").fill("0");
  await dialog.getByRole("button", { name: "Apply" }).click();
  await expect(dialog).toHaveCount(0);
  await expect(facets(page)).toContainText("Customer is");
  await expect(facets(page)).toContainText("and Total is at least 0");

  // the facet opens the filter again: any rule instead of all shows every order
  await facets(page).getByRole("button", { name: /^Customer is/ }).click();
  await dialog.getByRole("radio", { name: "Any of these" }).click();
  await dialog.getByRole("button", { name: "Apply" }).click();
  await expect(facets(page)).toContainText("or Total is at least 0");
  await expect(rows(page)).toHaveCount(all);

  // group by a field the view does not offer, by quarter
  await panel(page).click();
  await page.getByLabel("Custom group").selectOption({ label: "Order date" });
  await page.getByLabel("Period of Order date").selectOption("quarter");
  await page.getByLabel("Name of the search").fill("By quarter");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByRole("checkbox", { name: /By quarter/ })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.locator(".md-group-label").first()).toHaveText(/^Q[1-4] \d{4}$/);
  await expect(facets(page)).toHaveText(["By quarter"]);

  // groups open again after a record of one of them
  await page.locator(".md-group-header").first().click();
  await rows(page).first().click();
  await expect(page.locator(".md-form-title")).toBeVisible();
  await page.goBack();
  await expect(page.locator(".md-group-header").first()).toHaveAttribute("aria-expanded", "true");
  await expect(rows(page).first()).toBeVisible();

  await panel(page).click();
  await page.getByRole("button", { name: "Delete By quarter" }).click();
  await expect(page.getByRole("checkbox", { name: /By quarter/ })).toHaveCount(0);
});
