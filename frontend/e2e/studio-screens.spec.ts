// SPDX-License-Identifier: Apache-2.0
/** P18.7: lists, boards, searches and menus changed in the browser, for everyone. */
import { type APIRequestContext, expect, type Page, test } from "@playwright/test";
import { rpc } from "./rpc";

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

test.setTimeout(120_000); // many screens, each on a loaded machine

const MODEL = "contact.contact";
const shots = process.env.MODORA_SHOTS;

/** Screens and menus as their modules define them. */
async function clean(request: APIRequestContext) {
  const rows = await rpc(request, "studio.customization", "search", [[["model", "=", MODEL]]]);
  if (rows.length) await rpc(request, "studio.customization", "action_original", [], rows);
  const { menus } = await rpc(request, "studio.menu", "load");
  const made = menus.filter((one: { made: boolean }) => one.made).map((one: { id: number }) => one.id);
  await rpc(request, "studio.menu", "apply", [{ restore: menus.filter((one: { changed: boolean }) => one.changed).map((one: { id: number }) => one.id) }]);
  if (made.length) await rpc(request, "studio.menu", "apply", [{ delete: made.reverse() }]);
}

const bar = (page: Page) => page.getByRole("toolbar", { name: "Customize" });
const customize = async (page: Page) => {
  await page.getByRole("button", { name: "Customize this screen" }).click();
  await expect(bar(page)).toBeVisible();
};
const picture = async (page: Page, name: string) => {
  if (shots) await page.screenshot({ path: `${shots}/${name}.png` });
};

test("columns, their order, and what the list is sorted by", async ({ page }) => {
  await login(page);
  await clean(page.request);
  try {
    await page.goto("/web/contacts?view=list");
    await expect(page.getByRole("columnheader", { name: "Email" })).toBeVisible();
    await customize(page);
    const panel = page.getByRole("complementary", { name: "Parts and settings" });
    const columns = panel.getByRole("list", { name: "Columns" });
    await panel.getByRole("textbox", { name: "Find a field" }).fill("refer");
    await panel.getByRole("list", { name: "Fields not shown" }).getByRole("button", { name: "Reference" }).click();
    const added = columns.getByRole("button", { name: "Reference, field" });
    await expect(added).toBeVisible();
    // the list itself shows it at once
    await expect(page.getByRole("region", { name: "Preview" }).getByText("Reference")).toBeVisible();
    const names = () => columns.getByRole("listitem").allInnerTexts();
    const before = await names();
    await added.focus();
    await page.keyboard.press("Alt+ArrowUp");
    await expect.poll(async () => (await names()).indexOf("Reference")).toBe(before.length - 2);
    await columns.getByRole("button", { name: "Remove Email" }).click();
    await expect(columns.getByRole("button", { name: "Email, field" })).toHaveCount(0);
    // two changes in a row on a slow server: neither is lost
    await page.route("**/rpc/studio.customization/preview", async (route) => {
      await new Promise((done) => setTimeout(done, 700));
      await route.continue();
    });
    await columns.getByRole("button", { name: "Remove Phone" }).click();
    await columns.getByRole("button", { name: "Remove City" }).click();
    await expect(bar(page)).toContainText("5 unsaved changes");
    await expect(columns.getByRole("button", { name: /^(Phone|City), field/ })).toHaveCount(0);
    await page.unroute("**/rpc/studio.customization/preview");
    await bar(page).getByRole("button", { name: "Undo" }).click();
    await bar(page).getByRole("button", { name: "Undo" }).click();
    await expect(bar(page)).toContainText("3 unsaved changes");
    await panel.getByRole("combobox", { name: "Sorted by" }).selectOption({ label: "Reference" });
    await panel.getByText("Highest first").click();
    await expect(bar(page)).toContainText("5 unsaved changes");
    await picture(page, "studio-list");
    await bar(page).getByRole("button", { name: "Save" }).click();
    await expect(bar(page)).toHaveCount(0);
    await expect(page.getByRole("columnheader", { name: "Reference" })).toBeVisible();
    await expect(page.getByRole("columnheader", { name: "Email" })).toHaveCount(0);
    await page.reload();
    await expect(page.getByRole("columnheader", { name: "Reference" })).toBeVisible();
  } finally {
    await clean(page.request);
  }
});

test("a field on the cards, and a filter and a grouping of the search", async ({ page }) => {
  await login(page);
  await clean(page.request);
  const name = `Card ${Date.now() % 100000}`;
  const [id] = [await rpc(page.request, MODEL, "create", [{ name, ref: "REF-77", email: "card@example.com" }])].flat();
  try {
    await page.goto("/web/contacts?view=kanban");
    await customize(page);
    const panel = page.getByRole("complementary", { name: "Parts and settings" });
    await panel.getByRole("textbox", { name: "Find a field" }).fill("refer");
    await panel.getByRole("list", { name: "Fields not shown" }).getByRole("button", { name: "Reference" }).click();
    await expect(panel.getByRole("list", { name: "On the card" }).getByRole("button", { name: "Reference, field" })).toBeVisible();
    await picture(page, "studio-board");
    await bar(page).getByRole("button", { name: "Save" }).click();
    await expect(bar(page)).toHaveCount(0);

    await customize(page);
    await bar(page).getByText("Search", { exact: true }).click();
    await panel.getByRole("button", { name: "New filter…" }).click();
    const dialog = page.getByRole("dialog", { name: "New filter" });
    await dialog.getByRole("combobox", { name: "Field" }).selectOption({ label: "Reference" });
    await dialog.getByRole("combobox", { name: "Condition" }).selectOption({ label: "is" });
    await dialog.getByRole("textbox", { name: "Value" }).fill("REF-77");
    await dialog.getByRole("button", { name: "Apply" }).click();
    await panel.getByRole("button", { name: "Reference is REF-77, filter" }).click();
    await panel.getByRole("textbox", { name: "Label" }).fill("Seventy-seven");
    await page.keyboard.press("Enter");
    await expect(panel.getByRole("heading", { name: "Seventy-seven" })).toBeVisible();
    await panel.getByRole("button", { name: "Back" }).click();
    await panel.getByRole("combobox", { name: "Add a grouping" }).selectOption({ label: "Job position" });
    await expect(panel.getByRole("button", { name: "Job position, grouping" })).toBeVisible();
    await picture(page, "studio-search");
    await bar(page).getByRole("button", { name: "Save" }).click();
    await expect(bar(page)).toHaveCount(0);

    await page.getByRole("button", { name: /^(Filters|Search options)/ }).first().click();
    await page.getByText("Seventy-seven").first().click();
    await page.keyboard.press("Escape");
    const card = page.locator(".md-card").filter({ hasText: name });
    await expect(card).toContainText("REF-77");
    await expect(page.locator(".md-card")).toHaveCount(1);
  } finally {
    await rpc(page.request, MODEL, "unlink", [], [id]);
    await clean(page.request);
  }
});

test("menus: another name, another place, a new one, and what others see", async ({ page, browser }) => {
  await login(page);
  await clean(page.request);
  const other = await browser.newContext();
  const theirs = await other.newPage();
  try {
    await login(theirs, "demo");
    await theirs.goto("/web/contacts");
    const side = theirs.getByRole("navigation", { name: "Menu" });
    await expect(side.getByRole("link", { name: "Contacts" })).toBeVisible();

    await page.goto("/web/contacts");
    await page.getByRole("link", { name: "Arrange the menus" }).click();
    const tree = page.getByRole("region", { name: "The menus" });
    const panel = page.getByRole("complementary", { name: "The chosen menu" });
    const menus = page.getByRole("toolbar", { name: "Menus" });
    const under = tree.getByRole("list", { name: "Menus of Contacts", exact: true });
    await under.getByRole("button", { name: "Contacts" }).click();
    await panel.getByRole("textbox", { name: "Name" }).fill("Address book");
    await page.keyboard.press("Enter");
    // out of *Configuration*, by keyboard
    await tree.getByRole("button", { name: "Tags" }).first().focus();
    await page.keyboard.press("Alt+ArrowLeft");
    await expect(menus).toContainText("2 unsaved changes");
    await menus.getByRole("button", { name: "New menu…" }).click();
    const dialog = page.getByRole("dialog", { name: "New menu" });
    await dialog.getByRole("textbox", { name: "Name" }).fill("Firms");
    await dialog.getByRole("combobox", { name: "Opens" }).selectOption({ value: MODEL });
    await dialog.getByRole("button", { name: "Only some…" }).click();
    const rules = page.getByRole("dialog", { name: "The records it opens" });
    await rules.getByRole("combobox", { name: "Field" }).selectOption({ label: "Is a company" });
    await rules.getByRole("button", { name: "Apply" }).click();
    await dialog.getByRole("button", { name: "Add the menu" }).click();
    await picture(page, "studio-menus");
    await menus.getByRole("button", { name: "Save" }).click();
    await expect(menus).toContainText("For everyone");

    // the other user's page, open all the time
    await expect(side.getByRole("link", { name: "Address book" })).toBeVisible();
    await side.getByRole("link", { name: "Firms" }).click();
    await expect(theirs.getByRole("heading", { name: "Firms" })).toBeVisible();

    await menus.getByRole("button", { name: "Back to the original" }).click();
    await page.getByRole("alertdialog").getByRole("button", { name: "Back to the original" }).click();
    await expect(side.getByRole("link", { name: "Address book" })).toHaveCount(0);
    await expect(side.getByRole("link", { name: "Contacts" })).toBeVisible();
  } finally {
    await clean(page.request);
    await other.close();
  }
});

test("what was customized, downloaded as a module", async ({ page }) => {
  await login(page);
  await clean(page.request);
  try {
    const { version } = await rpc(page.request, "studio.customization", "load", [MODEL, "form"]);
    await rpc(page.request, "studio.customization", "apply", [MODEL, "form", [{ op: "remove", item: { tag: "field", name: "website" } }], version]);
    await page.goto("/web/export-customizations");
    await expect(page.getByText("Changed screens: 1")).toBeVisible();
    await page.getByLabel("Technical name").fill("Our Changes");
    await page.getByLabel("Technical name").press("Tab");
    await expect(page.getByText("Invalid module name")).toBeVisible();
    await page.getByLabel("Technical name").fill("our_changes");
    await page.getByLabel("Technical name").press("Tab");
    await expect(page.getByText("Changed screens: 1")).toBeVisible();
    await picture(page, "studio-export");
    const download = page.waitForEvent("download");
    await page.getByRole("button", { name: "Download" }).click();
    expect((await download).suggestedFilename()).toBe("our_changes.zip");
  } finally {
    await clean(page.request);
  }
});
