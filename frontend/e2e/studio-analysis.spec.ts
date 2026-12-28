// SPDX-License-Identifier: Apache-2.0
/** PLAN P22.5: a calendar for records that had none, and a dashboard with a number, a chart and
 * a list made in the browser, which somebody with fewer rights opens. */
import { type APIRequestContext, type Browser, expect, type Page, test } from "@playwright/test";
import { rpc } from "./rpc";

const MODEL = "contact.contact";

async function login(page: Page, name = "admin") {
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill(name);
  await page.getByLabel("Password").fill(name);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
}

async function clean(request: APIRequestContext) {
  const { menus } = await rpc(request, "studio.menu", "load", []);
  const made = menus.filter((menu: { made: boolean }) => menu.made).map((menu: { id: number }) => menu.id);
  if (made.length) await rpc(request, "studio.menu", "apply", [{ delete: made }]);
  const rows = await rpc(request, "studio.customization", "search", [[["model", "=", MODEL]]]);
  if (rows.length) await rpc(request, "studio.customization", "action_original", [], rows);
}

const shots = process.env.MODORA_SHOTS;
const picture = async (page: Page, name: string) => {
  if (shots) await page.screenshot({ path: `${shots}/${name}.png` });
};
const bar = (page: Page) => page.getByRole("toolbar", { name: "Customize" });
const panel = (page: Page) => page.getByRole("complementary", { name: "Parts and settings" });
const views = (page: Page) => page.getByRole("radiogroup", { name: "Views" });
const customize = async (page: Page) => {
  await page.getByRole("button", { name: "Customize this screen" }).click();
  await expect(bar(page)).toBeVisible();
};
const save = async (page: Page) => {
  await bar(page).getByRole("button", { name: "Save" }).click();
  await expect(bar(page)).toHaveCount(0);
};

async function another(browser: Browser): Promise<Page> {
  const theirs = await (await browser.newContext()).newPage();
  await login(theirs, "demo");
  return theirs;
}

test.setTimeout(150_000);

test("a calendar beside the list of records that had none", async ({ page, browser }) => {
  await login(page);
  await clean(page.request);
  const theirs = await another(browser);
  try {
    await page.goto("/web/contacts?view=list");
    await expect(page.getByRole("button", { name: "Customize this screen" })).toBeVisible();
    await expect(views(page).getByRole("radio", { name: "Calendar" })).toHaveCount(0);
    await customize(page);
    await panel(page).getByRole("region", { name: "Other views" }).getByRole("button", { name: "A calendar…" }).click();
    await expect(panel(page).getByRole("switch", { name: "Offered beside the list" })).toBeChecked();
    await panel(page).getByRole("combobox", { name: "Starts at" }).selectOption({ value: "create_date" });
    await panel(page).getByRole("combobox", { name: "Coloured by" }).selectOption({ label: "Country" });
    await expect(bar(page)).toContainText("unsaved");
    await picture(page, "studio-calendar");
    await save(page);
    await views(page).getByRole("radio", { name: "Calendar" }).click();
    await expect(page.locator(".md-cal-head")).toBeVisible();
    // everyone has it
    await theirs.goto("/web/contacts");
    await views(theirs).getByRole("radio", { name: "Calendar" }).click();
    await expect(theirs.locator(".md-cal-head")).toBeVisible();
  } finally {
    await clean(page.request);
    await theirs.context().close();
  }
});

test("a dashboard with a number, a chart and a list, opened with fewer rights", async ({ page, browser }) => {
  await login(page);
  await clean(page.request);
  const theirs = await another(browser);
  try {
    await page.goto("/web/contacts");
    await page.getByRole("link", { name: "Arrange the menus" }).click();
    await page.getByRole("region", { name: "The menus" }).getByRole("list", { name: "Menus of Contacts", exact: true }).getByRole("button", { name: "Contacts" }).click();
    const menus = page.getByRole("toolbar", { name: "Menus" });
    await menus.getByRole("button", { name: "New menu…" }).click();
    const dialog = page.getByRole("dialog", { name: "New menu" });
    await dialog.getByRole("textbox", { name: "Name" }).fill("Overview");
    await dialog.getByRole("combobox", { name: "Opens" }).selectOption({ value: MODEL });
    await dialog.getByRole("radio", { name: "A new dashboard" }).click();
    await dialog.getByRole("button", { name: "Add the menu" }).click();
    await menus.getByRole("button", { name: "Save" }).click();
    await expect(menus).toContainText("For everyone");
    await page.goto("/web/contacts");
    const side = page.getByRole("navigation", { name: "Menu" });
    await side.getByRole("link", { name: "Overview" }).click();
    await expect(page.locator(".md-kpi")).toHaveCount(1);

    await customize(page);
    // a number, of some of the records
    await panel(page).getByRole("button", { name: "New number…" }).click();
    const number = page.getByRole("dialog", { name: "New number" });
    await number.getByRole("textbox", { name: "Title" }).fill("Companies");
    await number.getByRole("button", { name: "Add", exact: true }).click();
    const mine = panel(page).getByRole("region", { name: "Companies settings" });
    await mine.getByRole("button", { name: "Only some…" }).click();
    const rules = page.getByRole("dialog", { name: "Which records" });
    await rules.getByRole("combobox", { name: "Field" }).selectOption({ label: "Is a company" });
    await rules.getByRole("button", { name: "Apply" }).click();
    await expect(mine.getByText(/Records where/)).toBeVisible();
    // a chart, whose drawing is changed where it is
    await panel(page).getByRole("button", { name: "Back" }).click();
    await panel(page).getByRole("button", { name: "New chart or list…" }).click();
    const tile = page.getByRole("dialog", { name: "New chart or list" });
    await tile.getByRole("textbox", { name: "Title" }).fill("By country");
    await tile.getByRole("combobox", { name: "Grouped by" }).selectOption({ label: "Country" });
    await tile.getByRole("button", { name: "Add", exact: true }).click();
    await panel(page).getByRole("button", { name: "Change its chart…" }).click();
    await expect(page.getByRole("navigation", { name: "Where you are" })).toContainText("By country: chart");
    await panel(page).getByRole("radio", { name: "Pie" }).click();
    await expect(bar(page)).toContainText("4 unsaved changes");
    await picture(page, "studio-dashboard-chart");
    await page.getByRole("button", { name: "The dashboard" }).click();
    // a list of other records
    await panel(page).getByRole("button", { name: "New chart or list…" }).click();
    await tile.getByRole("textbox", { name: "Title" }).fill("Our tags");
    await tile.getByRole("combobox", { name: "About" }).selectOption({ value: "contact.tag" });
    await tile.getByRole("radio", { name: "List" }).click();
    await tile.getByRole("button", { name: "Add", exact: true }).click();
    // and one that is not for everybody
    await panel(page).getByRole("button", { name: "Back" }).click();
    await panel(page).getByRole("button", { name: "New number…" }).click();
    await number.getByRole("textbox", { name: "Title" }).fill("Access rules");
    await number.getByRole("combobox", { name: "About" }).selectOption({ value: "sys.access" });
    await number.getByRole("button", { name: "Add", exact: true }).click();
    const preview = page.getByRole("region", { name: "Preview" });
    await expect(preview.getByRole("region", { name: "Our tags" }).locator("tbody tr").first()).toBeVisible();
    await picture(page, "studio-dashboard");
    await save(page);
    await expect(page.locator(".md-kpi")).toHaveCount(3);
    await picture(page, "studio-dashboard-done");

    await theirs.goto("/web/contacts");
    await theirs.getByRole("navigation", { name: "Menu" }).getByRole("link", { name: "Overview" }).click();
    await expect(theirs.getByRole("region", { name: "By country" })).toBeVisible();
    await expect(theirs.getByRole("region", { name: "Our tags" })).toBeVisible();
    await expect(theirs.locator(".md-kpi")).toHaveCount(2); // not the access rules
    const shown = await theirs.locator(".md-kpi", { hasText: "Companies" }).locator(".md-kpi-value").textContent();
    expect(Number(shown)).toBe(await rpc(theirs.request, MODEL, "search_count", [[["is_company", "=", true]]]));
    // the records behind it, and those of another model
    await theirs.locator(".md-kpi", { hasText: "Companies" }).click();
    await expect(theirs.locator(".md-list tbody tr").first()).toBeVisible();
    await theirs.goBack();
    await theirs.getByRole("region", { name: "Our tags" }).getByRole("button", { name: "Our tags" }).click();
    await expect(theirs.getByRole("heading", { name: /tag/i })).toBeVisible();
  } finally {
    await clean(page.request);
    await theirs.context().close();
  }
});
