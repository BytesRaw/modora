// SPDX-License-Identifier: Apache-2.0
/** PLAN P16.4: the relation widgets by keyboard, by touch and by mouse, with no more RPC
 * calls than before (one search when the list opens, one per pause in typing). */
import { type APIRequestContext, expect, type Page, test } from "@playwright/test";

async function login(page: Page) {
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
}

async function rpc(request: APIRequestContext, model: string, method: string, body: Record<string, unknown>) {
  const info = await (await request.get("/web/session/info")).json();
  const response = await request.post(`/rpc/${model}/${method}`, {
    headers: { "X-CSRF-Token": info.csrf_token },
    data: { ids: [], args: [], kwargs: {}, context: {}, ...body },
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json();
}

/** Counts the RPC calls of `method` the page sends from now on. */
function countCalls(page: Page, method: string): () => number {
  let count = 0;
  page.on("request", (request) => {
    if (request.url().includes(`/rpc/`) && request.url().endsWith(`/${method}`)) count += 1;
  });
  return () => count;
}

test.beforeEach(async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
  await login(page);
});

test("a company and tags by keyboard alone, with one search per pause", async ({ page }) => {
  await page.goto("/web/contacts/new");
  await page.getByLabel("Name", { exact: true }).fill("Keyboard Kim");
  const method = "contact.contact/name_search";
  const searches = countCalls(page, method);
  const searched = (text: string) =>
    page.waitForResponse((r) => r.url().endsWith(`/${method}`) && (r.request().postData() ?? "").includes(`"${text}"`));
  const company = page.getByRole("combobox", { name: "Company" });
  const opened = searched("");
  await company.focus(); // the list opens with the first companies: one search
  await opened;
  await expect(page.getByRole("listbox", { name: "Company" })).toBeVisible();
  expect(searches()).toBe(1);
  const typed = searched("Bluefin");
  await company.fill("Bluefin"); // one more after the pause
  await typed;
  await expect(page.getByRole("option", { name: "Bluefin Logistics", exact: true })).toBeVisible();
  expect(searches()).toBe(2);
  await company.press("Enter"); // the first match
  await expect(company).toHaveValue("Bluefin Logistics");

  // a tag that does not exist yet: "Create" with the arrow keys and Enter
  const friend = `Keyboard friend ${Date.now().toString(36)}`; // new on every run
  const tags = page.getByRole("combobox", { name: "Tags" });
  await tags.focus();
  const tagSearch = page.waitForResponse(
    (r) => r.url().endsWith("/contact.tag/name_search") && (r.request().postData() ?? "").includes(`"${friend}"`),
  );
  await tags.pressSequentially(friend, { delay: 10 });
  await tagSearch; // the rows of the whole name, not of a part typed so far
  const create = page.getByRole("option", { name: `Create "${friend}"` });
  await expect(create).toBeVisible();
  while ((await create.getAttribute("aria-selected")) !== "true") await tags.press("ArrowDown");
  await tags.press("Enter");
  const chip = page.locator(".md-chip", { hasText: friend });
  await expect(chip).toBeVisible();
  // Backspace in the empty input takes the last tag off again
  await tags.press("Backspace");
  await expect(chip).toHaveCount(0);
  await tags.pressSequentially(friend, { delay: 10 });
  await expect(page.getByRole("option", { name: friend, exact: true })).toBeVisible();
  await tags.press("Enter");
  await expect(chip).toBeVisible();

  await page.getByRole("button", { name: "Save" }).click();
  await expect(page).toHaveURL(/\/web\/contacts\/\d+$/);
  await page.reload();
  await expect(page.getByRole("combobox", { name: "Company" })).toHaveValue("Bluefin Logistics");
  await expect(page.locator(".md-chip", { hasText: friend })).toBeVisible();
});

test("create and edit a company in a dialog, open it from the field, search more", async ({ page }) => {
  // enough tags for "Search more…"
  const existing = await rpc(page.request, "contact.tag", "search_read", { args: [[["name", "=like", "Shelf %"]], ["id"]] });
  if (existing.length < 10) {
    await rpc(page.request, "contact.tag", "create", {
      args: [Array.from({ length: 10 }, (_, i) => ({ name: `Shelf ${String(i + 1).padStart(2, "0")}` }))],
    });
  }
  await page.goto("/web/contacts/new");
  await page.getByLabel("Name", { exact: true }).fill("Dialog Dana");
  const company = page.getByRole("combobox", { name: "Company" });
  await company.fill("Northwind Traders");
  await page.getByRole("option", { name: /Create and edit "Northwind Traders"/ }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("textbox", { name: "Name" })).toHaveValue("Northwind Traders");
  await dialog.getByRole("switch", { name: "Is a company" }).check();
  await dialog.getByRole("button", { name: "Save" }).click();
  await expect(dialog).toBeHidden();
  await expect(company).toHaveValue("Northwind Traders");

  // the open button shows the company in a dialog; this form keeps its edits
  await page.getByRole("button", { name: "Open Northwind Traders" }).click();
  await expect(page.getByRole("dialog").getByRole("textbox", { name: "Name" })).toHaveValue("Northwind Traders");
  await page.keyboard.press("Escape");
  await expect(page.getByLabel("Name", { exact: true })).toHaveValue("Dialog Dana");

  // more tags than the list shows: "Search more…" picks from a list in a dialog
  const tags = page.getByRole("combobox", { name: "Tags" });
  await tags.fill("Shelf");
  await page.getByRole("option", { name: "Search more…" }).click();
  const search = page.getByRole("dialog", { name: "Search: Tags" });
  await expect(search.locator("tr.md-record")).toHaveCount(10);
  await search.locator("tr.md-record", { hasText: "Shelf 10" }).click();
  await expect(search).toBeHidden();
  await expect(page.locator(".md-chip", { hasText: "Shelf 10" })).toBeVisible();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page).toHaveURL(/\/web\/contacts\/\d+$/);
});

test.describe("touch", () => {
  test.use({ hasTouch: true, viewport: { width: 390, height: 844 } });

  test("tags are added and removed by tapping", async ({ page }) => {
    await page.goto("/web/contacts/new");
    await page.getByLabel("Name", { exact: true }).fill("Touch Toni");
    const tags = page.getByRole("combobox", { name: "Tags" });
    await tags.tap();
    await tags.pressSequentially("VIP", { delay: 10 });
    await page.getByRole("option", { name: "VIP", exact: true }).tap();
    const chip = page.locator(".md-chip", { hasText: "VIP" });
    await expect(chip).toBeVisible();
    await chip.getByRole("button", { name: "Remove VIP" }).tap();
    await expect(chip).toHaveCount(0);
  });
});

test("action lines move with the keyboard and keep their order", async ({ page }) => {
  await page.goto("/web/automation-rules/new");
  await page.getByRole("textbox", { name: "Name" }).fill("Ordered actions");
  await page.getByLabel("Model").selectOption({ label: "Contact" });
  await page.getByLabel("Trigger").selectOption({ label: "Record created" });
  const lines = page.locator(".md-record-table tbody tr");
  for (const values of ['{"function": "First"}', '{"function": "Second"}']) {
    await page.getByRole("button", { name: "Add a line" }).click();
    const line = lines.last();
    await line.getByRole("textbox", { name: "Values" }).fill(values);
    await line.getByRole("textbox", { name: "Values" }).press("Tab");
  }
  // lift the second line with Space, move it up, drop it
  const handle = lines.nth(1).getByRole("button", { name: /Move line 2/ });
  await handle.focus();
  await page.keyboard.press("Space");
  await page.keyboard.press("ArrowUp");
  await page.keyboard.press("Space");
  await expect(page.getByText("Line moved to position 1 of 2.")).toBeAttached();
  await expect(lines.first().getByRole("textbox", { name: "Values" })).toHaveValue(/Second/);
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("button", { name: "Save" })).toBeHidden();
  await page.reload();
  await expect(lines.first().getByRole("textbox", { name: "Values" })).toHaveValue(/Second/);
  await expect(lines.nth(1).getByRole("textbox", { name: "Values" })).toHaveValue(/First/);
  // or it writes on the contacts of the tests after this one
  const made = await rpc(page.request, "sys.automation_rule", "search", { args: [[["name", "=", "Ordered actions"]]] });
  await rpc(page.request, "sys.automation_rule", "unlink", { ids: made });
});
