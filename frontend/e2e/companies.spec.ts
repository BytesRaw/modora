// SPDX-License-Identifier: Apache-2.0
/** The company switcher: companies with their branches, one click for the usual choices, ticks for
 * the others, and what a page learns of when an administrator adds a company. */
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

const companiesOf = async (page: Page): Promise<{ ids: number[]; names: string[] }> => {
  const info = await (await page.request.get("/web/session/info")).json();
  const name = (id: number) => info.allowed_companies.find((company: { id: number }) => company.id === id).name;
  return { ids: info.company_ids, names: info.company_ids.map(name) };
};
const switcherOf = (page: Page) => page.getByRole("button", { name: "Companies:" });
const open = async (page: Page) => {
  await switcherOf(page).click();
  const menu = page.getByRole("dialog", { name: "Companies" });
  await expect(menu).toBeVisible();
  return menu;
};

test("branches are told from their company, and one click shows the usual choices", async ({ page }) => {
  await login(page, "admin", "admin");
  await expect(switcherOf(page)).toHaveText(/My Company$/);
  let menu = await open(page);
  const row = (name: string) => menu.getByRole("button", { name: new RegExp(`${name}\\b`) });
  await expect(row("My Company")).toContainText("Main company");
  await expect(row("North Branch")).toContainText("Branch");
  // an icon tells the current company, with a word for who does not see it
  await expect(row("My Company")).toHaveAttribute("aria-current", "true");
  await expect(row("My Company").getByTitle("Current company")).toBeVisible();
  const left = async (name: string) => (await row(name).boundingBox())!.x;
  expect(await left("North Branch")).toBeGreaterThan(await left("My Company"));

  await menu.getByRole("button", { name: "With branches" }).click();
  await expect(switcherOf(page)).toHaveText(/My Company\+2$/);
  expect((await companiesOf(page)).names).toEqual(["My Company", "North Branch", "South Branch"]);

  // a company that is shown becomes the current one, and the others stay
  menu = await open(page);
  await expect(menu.getByTitle("Shown too")).toHaveCount(2);
  await row("South Branch").click();
  await expect(switcherOf(page)).toHaveText(/South Branch\+2$/);

  menu = await open(page);
  await expect(menu.getByRole("button", { name: "Whole group" })).toHaveAttribute("aria-pressed", "true");
  await menu.getByRole("button", { name: "All", exact: true }).click();
  await expect(switcherOf(page)).toHaveText(/South Branch\+\d+$/);
  expect((await companiesOf(page)).ids.length).toBeGreaterThanOrEqual(5);

  menu = await open(page);
  await menu.getByRole("button", { name: "This one" }).click();
  await expect(switcherOf(page)).toHaveText(/South Branch$/);
  expect((await companiesOf(page)).names).toEqual(["South Branch"]);
});

test("any other choice is ticked and applied at once, and closing forgets it", async ({ page }) => {
  await login(page, "admin", "admin");
  let menu = await open(page);
  await menu.getByRole("button", { name: "Choose companies…" }).click();
  await expect(menu.getByRole("checkbox", { name: /My Company/ })).toBeDisabled(); // the current one
  await menu.getByRole("checkbox", { name: /Harbour Jeddah/ }).check();
  await page.keyboard.press("Escape");
  await expect(menu).toHaveCount(0);
  expect((await companiesOf(page)).names).toEqual(["My Company"]);

  menu = await open(page);
  await menu.getByRole("button", { name: "Choose companies…" }).click();
  await menu.getByRole("checkbox", { name: /North Branch/ }).check();
  await menu.getByRole("checkbox", { name: /Harbour Trading/ }).check();
  await menu.getByRole("button", { name: "Show 3 companies" }).click();
  await expect(switcherOf(page)).toHaveText(/My Company\+2$/);
  expect((await companiesOf(page)).names).toEqual(["My Company", "North Branch", "Harbour Trading"]);
  // the choice outlives a new page load, and the lists follow it
  await page.goto("/web/deals?view=list");
  await expect(switcherOf(page)).toHaveText(/My Company\+2$/);
  await expect(page.locator("tr.md-record", { hasText: "Gate control" })).toBeVisible();
  await expect(page.locator("tr.md-record", { hasText: "Container tracking" })).toHaveCount(0);
});

test("the bar keeps the title of the page readable on small laptops and tablets", async ({ page }) => {
  await login(page, "admin", "admin");
  await page.goto("/web/industries");
  const title = page.locator(".md-breadcrumbs h1");
  for (const [width, named] of [[1440, true], [1280, true], [1024, false]] as const) {
    await page.setViewportSize({ width, height: 700 });
    await expect(switcherOf(page)).toBeVisible();
    await expect(page.locator(".md-company-name")).toBeVisible({ visible: named });
    expect(await title.evaluate((node) => node.scrollWidth - node.clientWidth), `at ${width} px`).toBe(0);
  }
  // the buttons of the search stay inside it, however long the filters in it are
  await page.goto("/web/shop-orders?view=list");
  await expect(page.locator("tr.md-record").first()).toBeVisible();
  const filters = page.getByRole("button", { name: "Filters and grouping" });
  for (const width of [1440, 1280, 1024, 900]) {
    await page.setViewportSize({ width, height: 700 });
    await filters.click();
    const panel = page.locator(".md-search-panel, .md-search-sheet").first();
    await expect(panel).toBeVisible();
    if (width === 1440) {
      for (const name of ["Customer", "Status"]) await panel.getByRole("checkbox", { name, exact: true }).click();
      await panel.getByLabel("Custom group").selectOption({ label: "Order date" });
    }
    await page.keyboard.press("Escape");
    const [button, box] = [await filters.boundingBox(), await page.locator(".md-navbar-search").boundingBox()];
    expect(button!.x + button!.width, `at ${width} px`).toBeLessThanOrEqual(box!.x + box!.width);
  }
});

test("on a phone it is a sheet, two taps from anywhere", async ({ browser }) => {
  const page = await (await browser.newContext({ viewport: { width: 390, height: 800 } })).newPage();
  await login(page, "admin", "admin");
  await page.getByRole("button", { name: /^User menu/ }).click();
  const menu = await open(page);
  await menu.getByRole("button", { name: /Harbour Trading/ }).click();
  await expect.poll(async () => (await companiesOf(page)).names).toEqual(["Harbour Trading"]);
});

test("who adds a company or is given one finds it in the switcher at once", async ({ browser }) => {
  const admin = await (await browser.newContext()).newPage();
  const demo = await (await browser.newContext()).newPage();
  await login(admin, "admin", "admin");
  await login(demo, "demo", "demo");
  const name = `Pier ${Date.now() % 100000}`;
  await admin.goto("/web/companies/new");
  await admin.getByRole("textbox", { name: "Name" }).first().fill(name);
  await admin.getByRole("tab", { name: "Users" }).click();
  await admin.getByRole("combobox", { name: "Users" }).fill("Demo");
  await admin.getByRole("option", { name: "Demo User" }).click();
  await admin.getByRole("button", { name: "Save" }).click();
  await expect(admin.locator(".md-form-title")).toHaveText(name);
  for (const page of [admin, demo]) {
    await expect(async () => {
      const menu = await open(page);
      try {
        await expect(menu.getByRole("button", { name: new RegExp(name) })).toBeVisible({ timeout: 1000 });
      } finally {
        await page.keyboard.press("Escape");
      }
    }).toPass({ timeout: 15_000 });
  }
  const [id] = await rpc(admin.request, "org.company", "search", [[["name", "=", name]]]);
  await rpc(admin.request, "org.company", "write", [{ active: false }], [id]);
});
