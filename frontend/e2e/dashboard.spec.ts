// SPDX-License-Identifier: Apache-2.0
/** PLAN P13.5: the shop's overview: numbers, charts, a pivot and a short list, each asked for
 * once, and the records behind them. */
import { expect, test } from "@playwright/test";
import { callsOf } from "./rpc";

test("a dashboard asks once per tile and opens the records behind them", async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await page.locator(".md-app-tile", { hasText: "Shop" }).click();
  await expect(page.locator("tr.md-record").first()).toBeVisible();

  const asked: string[] = [];
  page.on("request", (request) => {
    for (const call of callsOf(request)) {
      const [, method] = call.split("shop.order.");
      if (["aggregate_spec", "read_group_spec", "search_read_spec"].includes(method)) asked.push(method);
    }
  });
  await page.getByRole("link", { name: "Overview" }).click();
  await expect(page).toHaveURL(/\/web\/shop-overview$/);
  const drafts = page.locator(".md-kpi", { hasText: "Drafts this week" });
  await expect(drafts.locator(".md-kpi-value")).toHaveText(/^[1-9]/);
  await expect(drafts).toContainText("against");
  await expect(page.getByRole("region", { name: "Orders by status" }).locator("svg").first()).toBeVisible();
  await expect(page.getByRole("region", { name: "Status by month" }).locator(".md-pivot")).toContainText("Draft");
  const latest = page.getByRole("region", { name: "Latest orders" });
  await expect(latest.getByRole("row")).not.toHaveCount(1);
  expect(asked.sort()).toEqual([...Array(4).fill("aggregate_spec"), ...Array(3).fill("read_group_spec"), "search_read_spec"]);

  // a number opens its records, and back shows the dashboard again
  await drafts.click();
  await expect(page.locator(".md-facet", { hasText: "Drafts this week" })).toBeVisible();
  await expect(page.locator("tr.md-record").first()).toContainText("Draft");
  await page.goBack();
  await expect(drafts).toBeVisible();

  // a row opens its record
  const first = latest.getByRole("row").nth(1).getByRole("button").first();
  const name = (await first.textContent()) ?? "";
  await first.click();
  await expect(page.locator(".md-form-title")).toHaveText(name);
});
