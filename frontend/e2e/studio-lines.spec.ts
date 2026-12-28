// SPDX-License-Identifier: Apache-2.0
/** PLAN P22.4: the lines of an order get a column and a condition, their form becomes the
 * order's own, and a shared view says where else it shows; all in the browser. */
import { type APIRequestContext, expect, type Page, test } from "@playwright/test";
import { rpc } from "./rpc";

const ORDER = "shop.order";
const LINE = "shop.order.line";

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
  const rows = await rpc(request, "studio.customization", "search", [[["model", "in", [ORDER, LINE]]]]);
  if (rows.length) await rpc(request, "studio.customization", "action_original", [], rows);
}

const shots = process.env.MODORA_SHOTS;
const picture = async (page: Page, name: string) => {
  if (shots) await page.screenshot({ path: `${shots}/${name}.png` });
};
const bar = (page: Page) => page.getByRole("toolbar", { name: "Customize" });
const panel = (page: Page) => page.getByRole("complementary", { name: "Parts and settings" });
const label = (page: Page) => panel(page).getByRole("textbox", { name: "Label" });
const lines = (page: Page) => page.locator("[data-field='line_ids']");

/** An order with two lines, one of them with a note. */
async function order(request: APIRequestContext): Promise<number> {
  const [customer] = await rpc(request, "contact.contact", "search", [[], 0, 1]);
  const made = await rpc(request, ORDER, "create", [
    [{ customer_id: customer, line_ids: [["create", 0, { product: "Desk", quantity: 1, price: 5, note: "Fragile" }], ["create", 0, { product: "Lamp", quantity: 7, price: 2 }]] }],
  ]);
  return [made].flat()[0];
}

const customizeLines = async (page: Page, id: number) => {
  await page.goto(`/web/shop.action_orders/${id}`);
  await expect(lines(page).getByText("Total").first()).toBeVisible();
  await page.getByRole("button", { name: "Customize this screen" }).click();
  await expect(bar(page)).toBeVisible();
  await page.getByRole("region", { name: "The form" }).locator("[data-part='field:line_ids']").click();
};
const save = async (page: Page) => {
  await bar(page).getByRole("button", { name: "Save" }).click();
  await expect(bar(page)).toHaveCount(0);
};

test.setTimeout(120_000);

test("a column and a condition in the lines of an order", async ({ page }) => {
  await login(page);
  await clean(page.request);
  const id = await order(page.request);
  try {
    await customizeLines(page, id);
    await picture(page, "studio-lines-field");
    const settings = panel(page).getByRole("region", { name: "Its lines" });
    await settings.getByRole("group", { name: "List", exact: true }).getByRole("button", { name: "Change…" }).click();
    await expect(page.getByRole("navigation", { name: "Where you are" })).toContainText("list");
    await panel(page).getByRole("list", { name: "Fields not shown" }).getByRole("button", { name: "Notes", exact: true }).click();
    const note = panel(page).getByRole("list", { name: "Columns" }).getByRole("button", { name: "Notes, field" });
    await note.click();
    // only for many of them
    const mine = panel(page).getByRole("region", { name: "Notes settings" });
    await mine.getByRole("textbox", { name: "Label" }).fill("Remark");
    await mine.getByRole("textbox", { name: "Label" }).press("Enter");
    await panel(page).getByRole("region", { name: "Remark settings" }).getByRole("group", { name: "Hidden", exact: true }).getByRole("radio", { name: "When…" }).click();
    const rules = page.getByRole("dialog", { name: "Hide it when" });
    await rules.getByRole("combobox", { name: "Field" }).selectOption({ label: "Quantity" });
    await rules.getByRole("combobox", { name: "Condition" }).selectOption({ label: "is more than" });
    await rules.getByRole("spinbutton").or(rules.getByRole("textbox")).first().fill("5");
    await rules.getByRole("button", { name: "Apply" }).click();
    await expect(rules).toBeHidden();
    await expect(page.getByRole("region", { name: "Preview" }).getByText("Remark")).toBeVisible();
    await picture(page, "studio-lines-list");
    await save(page);

    await expect(lines(page).getByRole("columnheader", { name: "Remark" })).toBeVisible();
    const cells = lines(page).locator("tbody tr");
    await expect(cells.nth(0).getByLabel("Remark")).toHaveValue("Fragile");
    await expect(cells.nth(1).getByLabel("Remark")).toHaveCount(0); // seven lamps
    await picture(page, "studio-lines-done");
  } finally {
    await clean(page.request);
    await rpc(page.request, ORDER, "unlink", [], [id]);
  }
});

test("the form of a line for this field only, and the shared one for all", async ({ page }) => {
  await login(page);
  await clean(page.request);
  const id = await order(page.request);
  try {
    await customizeLines(page, id);
    const form = panel(page).getByRole("region", { name: "Its lines" }).getByRole("group", { name: "Form of a line" });
    await form.getByRole("button", { name: "Change it here only…" }).click();
    const canvas = page.getByRole("region", { name: "The form" });
    await expect(canvas.getByText("Desk").first()).toBeVisible(); // the first line of this order
    await canvas.getByRole("button", { name: "Product, field" }).click();
    await label(page).fill("Article");
    await label(page).press("Enter");
    await expect(canvas.getByRole("button", { name: "Article, field" })).toBeVisible();
    await picture(page, "studio-lines-form");
    // back in the form, the field says it has one of its own
    await page.getByRole("navigation", { name: "Where you are" }).getByRole("button", { name: "The form" }).click();
    await canvas.locator("[data-part='field:line_ids']").click();
    await expect(form.getByRole("button", { name: "As everywhere" })).toBeVisible();
    await save(page);
    await lines(page).getByRole("button", { name: "Open line 1" }).click();
    await expect(page.getByRole("dialog").getByRole("textbox", { name: "Article" })).toHaveValue("Desk");
    await page.keyboard.press("Escape");

    // as everywhere again, and changed everywhere
    await customizeLines(page, id);
    await form.getByRole("button", { name: "As everywhere" }).click();
    await expect(form.getByRole("button", { name: "Everywhere…" })).toBeEnabled();
    await save(page);
    await customizeLines(page, id);
    await form.getByRole("button", { name: "Everywhere…" }).click();
    await expect(page.getByText(/also shows the lines of .*Order/)).toBeVisible();
    await page.getByRole("region", { name: "The form" }).getByRole("button", { name: "Product, field" }).click();
    await label(page).fill("Thing");
    await label(page).press("Enter");
    await bar(page).getByRole("button", { name: "Save" }).click();
    // back at the order
    await expect(page.getByRole("region", { name: "The form" }).locator("[data-part='field:line_ids']")).toBeVisible();
    await bar(page).getByRole("button", { name: "Close" }).click();
    await lines(page).getByRole("button", { name: "Open line 1" }).click();
    await expect(page.getByRole("dialog").getByRole("textbox", { name: "Thing" })).toHaveValue("Desk");
  } finally {
    await clean(page.request);
    await rpc(page.request, ORDER, "unlink", [], [id]);
  }
});
