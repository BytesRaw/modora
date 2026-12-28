// SPDX-License-Identifier: Apache-2.0
/** PLAN P22.2 and P22.3: an administrator adds "Mark as reviewed" to contacts and a counter of
 * related records, without code; who it is not for neither sees nor can call it. */
import { type APIRequestContext, expect, type Page, test } from "@playwright/test";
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
  const rows = await rpc(request, "studio.customization", "search", [[["model", "=", MODEL]]]);
  if (rows.length) await rpc(request, "studio.customization", "action_original", [], rows);
}

const one = (made: number | number[]): number => [made].flat()[0];
const shots = process.env.MODORA_SHOTS;
const picture = async (page: Page, name: string) => {
  if (shots) await page.screenshot({ path: `${shots}/${name}.png` });
};
const bar = (page: Page) => page.getByRole("toolbar", { name: "Customize" });
const customize = async (page: Page) => {
  await page.getByRole("button", { name: "Customize this screen" }).click();
  await expect(bar(page)).toBeVisible();
};
const save = async (page: Page) => {
  await bar(page).getByRole("button", { name: "Save" }).click();
  await expect(bar(page)).toHaveCount(0);
};
/** *Mark as reviewed*: a button that sets the reference. */
const reviewed = async (page: Page) => {
  const dialog = page.getByRole("dialog", { name: "New button" });
  await dialog.getByRole("textbox", { name: "Label", exact: true }).fill("Mark as reviewed");
  await dialog.getByRole("combobox", { name: "Add a value" }).selectOption({ label: "Reference" });
  await dialog.getByRole("textbox", { name: "Reference" }).fill("REVIEWED");
  await picture(page, "studio-button-dialog");
  await dialog.getByRole("button", { name: "Add the button" }).click();
  await expect(dialog).toBeHidden();
};

test.setTimeout(120_000);

test("Mark as reviewed on the form, for administrators and some records only", async ({ page, browser }) => {
  await login(page);
  await clean(page.request);
  const person = one(await rpc(page.request, MODEL, "create", [{ name: "Reviewed Rita", email: "rita@example.com" }]));
  const other = await browser.newContext();
  const theirs = await other.newPage();
  try {
    await page.goto(`/web/contacts/${person}`);
    await customize(page);
    const panel = page.getByRole("complementary", { name: "Parts and settings" });
    await panel.getByRole("button", { name: "Button…" }).click();
    await reviewed(page);
    const settings = panel.getByRole("region", { name: "Mark as reviewed settings" });
    await expect(settings.getByRole("group", { name: "What it does" })).toContainText("sets Reference");
    await settings.getByLabel("Icon").selectOption({ label: "Check mark" });
    await settings.getByRole("radio", { name: "Main" }).click();
    await settings.getByLabel("Asks first").fill("Is everything right?");
    await settings.getByLabel("Asks first").press("Enter");
    // only for administrators, and until it is done
    await settings.getByRole("combobox", { name: "Only for" }).fill("admin");
    await page.getByRole("option", { name: /Administrator/ }).first().click();
    await expect(settings.getByText("Others neither see nor can use it.")).toBeVisible();
    await settings.getByRole("radio", { name: "Some…" }).click();
    const rules = page.getByRole("dialog", { name: "Offer it on records where" });
    await rules.getByRole("combobox", { name: "Field" }).selectOption({ label: "Reference" });
    await rules.getByRole("combobox", { name: "Condition" }).selectOption({ label: "is not set" });
    await rules.getByRole("button", { name: "Apply" }).click();
    await expect(settings.getByRole("group", { name: "On which records" })).toContainText("Reference is not set");
    await picture(page, "studio-button-settings");
    await save(page);

    // the one it is not for: neither on the form, nor by hand
    await login(theirs, "demo");
    await theirs.goto(`/web/contacts/${person}`);
    await expect(theirs.getByRole("textbox", { name: "Name", exact: true })).toHaveValue("Reviewed Rita");
    await expect(theirs.getByRole("button", { name: "Mark as reviewed" })).toHaveCount(0);
    const [made] = await rpc(page.request, "sys.action", "search", [[["name", "=", "Mark as reviewed"]]]);
    const refused = await rpc(theirs.request, "sys.action", "run", [[person]], [made]).catch((error: Error) => error.message);
    expect(refused).toMatch(/AccessError|not allowed|may not/);

    await page.getByRole("button", { name: "Mark as reviewed" }).click();
    const question = page.getByRole("alertdialog");
    await expect(question).toContainText("Is everything right?");
    await question.getByRole("button", { name: "Mark as reviewed" }).click();
    await page.getByRole("tab", { name: "Other" }).click();
    await expect(page.getByRole("textbox", { name: "Reference" })).toHaveValue("REVIEWED");
    await expect(page.getByRole("button", { name: "Mark as reviewed" })).toHaveCount(0); // it is done
  } finally {
    await clean(page.request);
    await rpc(page.request, MODEL, "unlink", [], [person]);
    await other.close();
  }
});

test("a button in the rows of a list works on its row", async ({ page }) => {
  await login(page);
  await clean(page.request);
  const name = `Row ${Date.now() % 100000}`;
  const people = [one(await rpc(page.request, MODEL, "create", [{ name: `${name} A` }])), one(await rpc(page.request, MODEL, "create", [{ name: `${name} B` }]))];
  try {
    await page.goto("/web/contacts?view=list");
    await customize(page);
    await page.getByRole("complementary", { name: "Parts and settings" }).getByRole("button", { name: "New button…" }).click();
    await reviewed(page);
    await save(page);
    await page.getByRole("searchbox").fill(name);
    await page.getByRole("searchbox").press("Enter");
    const row = page.getByRole("row", { name: new RegExp(`${name} B`) });
    await expect(page.getByRole("button", { name: "Mark as reviewed" })).toHaveCount(2);
    await picture(page, "studio-button-rows");
    await row.getByRole("button", { name: "Mark as reviewed" }).click();
    await expect.poll(async () => (await rpc(page.request, MODEL, "read", [["ref"]], people)).map((found: { ref: string | null }) => found.ref || "")).toEqual(["", "REVIEWED"]);
    await expect(page).toHaveURL(/contacts/); // the row did not open
    await expect(row).toBeVisible();
  } finally {
    await clean(page.request);
    await rpc(page.request, MODEL, "unlink", [], people);
  }
});

test("a counter shows how many there are, and opens them", async ({ page }) => {
  await login(page);
  await clean(page.request);
  const company = one(await rpc(page.request, MODEL, "create", [{ name: "Counted Company", is_company: true }]));
  const people: number[] = [];
  for (const name of ["Counted Ann", "Counted Bob"]) people.push(one(await rpc(page.request, MODEL, "create", [{ name, parent_id: company }])));
  try {
    await page.goto(`/web/contacts/${company}`);
    await customize(page);
    const panel = page.getByRole("complementary", { name: "Parts and settings" });
    await panel.getByRole("button", { name: "Counter…" }).click();
    const dialog = page.getByRole("dialog", { name: "New counter" });
    const counts = dialog.getByLabel("Counts");
    const label = (await counts.locator("option").allInnerTexts()).find((text) => /^Contact \((Company|Parent|Belongs)/i.test(text)) as string;
    await counts.selectOption({ label });
    await dialog.getByRole("textbox", { name: "Label", exact: true }).fill("Staff");
    await dialog.getByRole("button", { name: "Add the counter" }).click();
    await expect(page.getByRole("group", { name: "Counters" }).getByRole("button", { name: "Staff, counter" })).toBeVisible();
    await save(page);
    const counter = page.getByRole("button", { name: /2\s*Staff/ });
    await expect(counter).toBeVisible();
    await picture(page, "studio-counter");
    await counter.click();
    await expect(page.getByText("Counted Ann").first()).toBeVisible();
    await expect(page.getByText("Counted Bob").first()).toBeVisible();
    await expect(page.getByText("Counted Company", { exact: true }).first()).toBeVisible(); // the way back
    await expect(page.getByRole("group", { name: "Pager" })).toContainText("2");
  } finally {
    await clean(page.request);
    await rpc(page.request, MODEL, "unlink", [], [...people, company]);
  }
});
