// SPDX-License-Identifier: Apache-2.0
/** PLAN P6.9 (M2): create, edit, search and group contacts in the browser. */
import { expect, type Page, test } from "@playwright/test";

async function login(page: Page) {
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
}

async function openContacts(page: Page, view: "Kanban" | "List" = "List") {
  await page.locator(".md-app-tile", { hasText: "Contacts" }).click();
  await expect(page.locator(".md-breadcrumbs h1")).toHaveText("Contacts");
  await page.locator(".md-switcher").getByRole("radio", { name: view }).click();
}

test.beforeEach(async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
  await login(page);
});

test("search, filter and group contacts", async ({ page }) => {
  await openContacts(page);
  const rows = page.locator("tr.md-record");
  await expect(rows).toHaveCount(9); // the demo's seven, and the two users who hold its meetings

  // search a field: the facet narrows the list
  await page.getByLabel("Search", { exact: true }).fill("dune");
  await page.getByLabel("Search", { exact: true }).press("Enter");
  await expect(page.locator(".md-facet")).toContainText("dune");
  await expect(rows).toHaveCount(2);
  await page.getByRole("button", { name: "Remove facet" }).click();
  await expect(rows).toHaveCount(9);

  // a predefined filter
  await page.getByRole("button", { name: "Filters and grouping" }).click();
  await page.getByRole("checkbox", { name: "Companies" }).click();
  await page.keyboard.press("Escape");
  await expect(rows).toHaveCount(3);
  await page.getByRole("button", { name: "Remove facet" }).click();

  // group by country: groups with counts, expanded on click
  await page.getByRole("button", { name: "Filters and grouping" }).click();
  await page.getByRole("checkbox", { name: "Country" }).click();
  await page.keyboard.press("Escape");
  const france = page.locator(".md-group-header", { hasText: "France" });
  await expect(france.locator(".md-group-count")).toHaveText("2");
  await france.click();
  await expect(page.locator(".md-group-section", { hasText: "France" }).locator("tr.md-record")).toHaveCount(2);

  // the kanban view groups too, in columns
  await page.locator(".md-switcher").getByRole("radio", { name: "Kanban" }).click();
  await expect(page.locator(".md-column", { hasText: "Saudi Arabia" }).locator(".md-card")).toHaveCount(2);
});

test("create and edit a contact", async ({ page }) => {
  await openContacts(page);
  await page.getByRole("button", { name: "New", exact: true }).click();
  await expect(page.locator(".md-form-title")).toHaveText("New");
  await page.getByLabel("Name", { exact: true }).fill("Nadia Rahman");
  await page.getByLabel("Job position").fill("Account Manager");
  // Many2one autocomplete: pick the company
  const company = page.getByRole("combobox", { name: "Company" });
  await company.fill("Blue");
  await page.getByRole("option", { name: "Bluefin Logistics" }).click();
  // onchange copied the company's address
  await expect(page.getByLabel("City")).toHaveValue("Marseille");
  // Many2many tags
  await page.getByRole("combobox", { name: "Tags" }).fill("VI");
  await page.getByRole("option", { name: "VIP" }).click();
  await page.getByLabel("Email").fill("nadia@bluefin.example");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.locator(".md-form-title")).toHaveText("Bluefin Logistics, Nadia Rahman");
  await expect(page).toHaveURL(/\/web\/contacts\/\d+$/);
  await expect(page.locator(".md-chip", { hasText: "VIP" })).toBeVisible();

  // edit and save again
  await page.getByLabel("Phone").fill("+33 6 00 00 00 01");
  await page.getByLabel("Phone").press("Tab");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("button", { name: "Save" })).toBeHidden();

  // back to the list: the new contact is there
  await page.locator(".md-breadcrumbs").getByRole("button", { name: "Contacts" }).click();
  const row = page.locator("tr.md-record", { hasText: "Nadia Rahman" });
  await expect(row).toContainText("+33600000001"); // stored in E.164
  await expect(row).toContainText("VIP");

  // a company with a contact line added in the form
  await page.getByRole("button", { name: "New", exact: true }).click();
  await page.getByLabel("Is a company").check();
  await page.getByLabel("Name", { exact: true }).fill("Harbor Tools");
  await page.getByRole("tab", { name: "Contacts" }).click();
  await page.getByRole("button", { name: "Add a line" }).click();
  const person = page.getByRole("dialog");
  await person.getByLabel("Name", { exact: true }).fill("Leo Park");
  await person.getByRole("button", { name: "Done", exact: true }).click();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.locator(".md-form-title")).toHaveText("Harbor Tools");
  // people are cards, or rows for who likes a list
  const people = page.locator("[data-field='child_ids']");
  await expect(people.getByRole("article")).toHaveCount(1);
  await expect(people.getByRole("article", { name: "Line 1: Leo Park" })).toContainText("Leo Park");
  await people.getByRole("radio", { name: "List" }).click();
  await expect(people.locator("tbody tr")).toContainText("Leo Park");
  await people.getByRole("radio", { name: "Board" }).click();
});

test("the selection's floating bar and a typed pager range", async ({ page }) => {
  await openContacts(page);
  const rows = page.locator("tr.md-record");
  await expect(rows.first()).toBeVisible();
  const total = await rows.count();
  await rows.nth(0).getByRole("checkbox").check();
  await rows.nth(1).getByRole("checkbox").check();
  const bar = page.getByRole("toolbar", { name: "Selection" });
  await expect(bar).toContainText("2 selected");
  await expect(bar.getByRole("button", { name: "Delete" })).toBeVisible();
  await expect(rows.nth(0)).toHaveClass(/md-selected/);
  await bar.getByRole("button", { name: "Clear the selection" }).click();
  await expect(bar).toBeHidden();
  // select all with the header's box, then none
  await page.getByRole("checkbox", { name: "Select all" }).check();
  await expect(bar).toContainText(`${total} selected`);
  await page.getByRole("checkbox", { name: "Select all" }).uncheck();
  await expect(bar).toBeHidden();

  // the range of the pager is typed: 1-3 shows three records
  await page.locator(".md-pager-range").click();
  await page.getByLabel("Records shown").fill("1-3");
  await page.getByLabel("Records shown").press("Enter");
  await expect(rows).toHaveCount(3);
  await expect(page.locator(".md-pager-range")).toHaveText("1-3");
  await page.getByRole("button", { name: "Next page" }).click();
  await expect(page.locator(".md-pager-range")).toHaveText("4-6");
});

test("the list fills the stage; deleting asks in the client's own dialog", async ({ page }) => {
  await openContacts(page);
  const rows = page.locator("tr.md-record");
  await expect(rows.first()).toBeVisible();
  const total = await rows.count();
  // the rows' box reaches the bottom of the stage, less the stage's own padding
  const stage = await page.locator(".md-main").boundingBox();
  const box = await page.locator(".md-action > .md-list > .md-scroll").boundingBox();
  expect(stage && box && stage.y + stage.height - (box.y + box.height)).toBeLessThanOrEqual(40);

  await rows.nth(0).getByRole("checkbox").check();
  await page.getByRole("toolbar", { name: "Selection" }).getByRole("button", { name: "Delete" }).click();
  const dialog = page.getByRole("alertdialog", { name: "Delete this record?" });
  await expect(dialog).toContainText("This cannot be undone.");
  // a destructive question starts on Cancel: Enter never deletes by accident
  await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(rows).toHaveCount(total);
});
