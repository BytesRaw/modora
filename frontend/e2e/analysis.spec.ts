// SPDX-License-Identifier: Apache-2.0
/** PLAN P13.1, P13.2: the pivot table and the charts of the demo orders. */
import { expect, type Page, type Request, test } from "@playwright/test";
import { callsOf } from "./rpc";

const grouped = (request: Request) => callsOf(request).filter((call) => call.endsWith(".read_group_spec"));

async function openOrders(page: Page, view: "Pivot" | "Graph") {
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await page.locator(".md-app-tile", { hasText: "Shop" }).click();
  await expect(page.locator("tr.md-record").first()).toBeVisible();
  await page.locator(".md-switcher").getByRole("radio", { name: view }).click();
}

test.beforeEach(async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
});

test("pivot: expand, sort, flip, download, open the records", async ({ page }) => {
  test.slow(); // the first page of a new server, and many steps
  await openOrders(page, "Pivot");
  const table = page.locator(".md-pivot");
  const total = table.locator("tbody tr").first();
  await expect(total.getByRole("rowheader")).toHaveText("Total");
  await expect(page.getByRole("button", { name: "New", exact: true })).toBeHidden();

  // a second level of rows; opening a customer asks one question
  await page.getByRole("button", { name: "Add to rows" }).click();
  await page.getByRole("menuitem", { name: "Status", exact: true }).click();
  const first = table.locator('tbody tr[data-level="1"]').first();
  await expect(first.locator("[aria-expanded=false]")).toBeVisible();
  const asked: string[] = [];
  page.on("request", (request) => asked.push(...grouped(request)));
  await first.locator("[aria-expanded]").click();
  await expect(table.locator('tbody tr[data-level="2"]').first()).toBeVisible();
  expect(asked).toHaveLength(1);
  // folding and opening again asks nothing
  await first.locator("[aria-expanded]").click();
  await expect(table.locator('tbody tr[data-level="2"]')).toHaveCount(0);
  await first.locator("[aria-expanded]").click();
  await expect(table.locator('tbody tr[data-level="2"]').first()).toBeVisible();
  expect(asked).toHaveLength(1);

  // sorted by the last column (the total)
  const sorter = table.locator("thead tr").last().getByRole("button").last();
  await sorter.click();
  await expect(table.locator("th[aria-sort=descending]")).toHaveCount(1);
  await sorter.click();
  await expect(table.locator("th[aria-sort=ascending]")).toHaveCount(1);

  const [download] = await Promise.all([page.waitForEvent("download"), page.getByRole("button", { name: "Download" }).click()]);
  expect(download.suggestedFilename()).toBe("Orders.xlsx");

  const rows = page.getByRole("group", { name: "Rows" });
  const chips = await rows.locator(".md-axis-chip").allTextContents();
  await page.getByRole("button", { name: "Flip" }).click();
  await expect(page.getByRole("group", { name: "Columns" }).locator(".md-axis-chip")).toHaveText(chips);

  // the number behind the whole table: every order, as a facet that goes away again
  await table.locator("tbody tr").first().locator("td button").last().click();
  await expect(page.locator("tr.md-record").first()).toBeVisible();
  const facet = page.locator(".md-facet[data-kind=drill]");
  await expect(facet).toHaveText("All records");
  await facet.getByRole("button", { name: "Remove facet" }).click();
  await expect(facet).toBeHidden();
  // back in the pivot, it is as it was left
  await page.locator(".md-switcher").getByRole("radio", { name: "Pivot" }).click();
  await expect(page.getByRole("group", { name: "Columns" }).locator(".md-axis-chip")).toHaveText(chips);
});

for (const [name, mark] of [["Bars", ".md-chart-bar"], ["Lines", ".md-chart-dot"], ["Pie", ".md-chart-piece"]]) {
  test(`graph: ${name.toLowerCase()} open the matching list`, async ({ page }) => {
    await openOrders(page, "Graph");
    await page.getByRole("radiogroup", { name: "Chart" }).getByRole("radio", { name }).click();
    await expect(page.locator(mark).first()).toBeVisible();
    await page.locator(".md-chart-frame").focus();
    await page.keyboard.press("ArrowRight");
    const said = (await page.locator(".md-chart [aria-live]").textContent()) ?? "";
    expect(said).toContain(":");
    const box = await page.locator('[data-mark="0:0"]').boundingBox();
    if (!box) throw new Error("no mark");
    // a ring's box has a hole: Enter picks it, the pointer the others
    if (name === "Pie") await page.keyboard.press("Enter");
    else await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
    await expect(page.locator("tr.md-record").first()).toBeVisible();
    const facet = page.locator(".md-facet[data-kind=drill]");
    await expect(facet).toHaveText(said.slice(0, said.lastIndexOf(":")).replace(", ", " · "));
  });
}

test("graph: the numbers as a table", async ({ page }) => {
  await openOrders(page, "Graph");
  await expect(page.locator(".md-chart-bar").first()).toBeVisible();
  await page.getByRole("button", { name: "Table", exact: true }).click();
  await expect(page.locator(".md-pivot tbody tr").first()).toBeVisible();
});
