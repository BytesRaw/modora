// SPDX-License-Identifier: Apache-2.0
/** PLAN P11.6: the company switcher chooses the current company and the companies shown too. */
import { type APIRequestContext, expect, type Page, test } from "@playwright/test";

async function login(page: Page, user: string, password: string) {
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill(user);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
}

async function rpc(request: APIRequestContext, model: string, method: string, args: unknown[] = [], ids: number[] = []) {
  const info = await (await request.get("/web/session/info")).json();
  const response = await request.post(`/rpc/${model}/${method}`, {
    headers: { "X-CSRF-Token": info.csrf_token },
    data: { ids, args, kwargs: {}, context: {} },
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json();
}

test("the company switcher keeps its choice with the session", async ({ browser }) => {
  const admin = await (await browser.newContext()).newPage();
  await login(admin, "admin", "admin");
  const name = `Branch ${Date.now() % 100000}`;
  const created = await rpc(admin.request, "org.company", "create", [{ name }]);
  const branchId: number = Array.isArray(created) ? created[0] : created;
  const [[demoId]] = await rpc(admin.request, "auth.user", "name_search", ["Demo User"]);
  await rpc(admin.request, "auth.user", "write", [{ company_ids: [["link", branchId]] }], [demoId]);

  const demo = await (await browser.newContext()).newPage();
  await login(demo, "demo", "demo");
  const switcher = demo.getByRole("button", { name: "Companies" });
  await expect(switcher).toBeVisible();
  const main = (await switcher.locator(".md-company-name").textContent()) ?? "";
  expect(main).not.toContain(name);

  // make the branch the current company: the page reloads under it
  await switcher.click();
  await demo.getByRole("menuitemradio", { name }).click();
  await expect(switcher).toHaveText(`Companies: ${name}`); // the hidden prefix names the button
  let info = await (await demo.request.get("/web/session/info")).json();
  expect(info.company_ids).toEqual([branchId]);

  // show the main company's records too
  await switcher.click();
  await demo.getByRole("menuitemcheckbox", { name: main }).click();
  await expect(switcher).toHaveText(`Companies: ${name}+1`);
  info = await (await demo.request.get("/web/session/info")).json();
  expect(info.company_ids[0]).toBe(branchId);
  expect(info.company_ids).toHaveLength(2);

  // the choice outlives a new page load
  await demo.goto("/web");
  await expect(demo.getByRole("button", { name: "Companies" })).toHaveText(`Companies: ${name}+1`);
  await rpc(admin.request, "auth.user", "write", [{ company_ids: [["unlink", branchId]] }], [demoId]);
});
